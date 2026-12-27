"""L6-C Vertical Grading, Underground Space, Spatial Fields & Municipal Capacity Router (`/api/v1/harness-engineering`).

Endpoints:
- POST /api/v1/harness-engineering/vertical-grading
- POST /api/v1/harness-engineering/underground-space
- POST /api/v1/harness-engineering/spatial-hydrology
- POST /api/v1/harness-engineering/wind-ventilation
- POST /api/v1/harness-engineering/municipal-capacity

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strictly READ-ONLY on `workspace.duckdb` and `project-materials.duckdb`.
- All DEM file reads are strictly confined to `folder.resolve()` (`allowed_dem_root` / `allowed_root`);
  external paths, `..` traversal, and symlinks return HTTP 400.
- All L6-C persisted results live exclusively inside `<project_dir>/harness-proposals.duckdb`
  via `_DB_LOCK` and `_DB_CONFIG`, and ONLY persist when `persist=True` AND `status != "insufficient_data"`.
- `except StoreError` ALWAYS precedes `except (ValueError, *_GEOM_ERRORS)` so StoreError HTTP status codes are preserved.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import math
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from shapely import force_2d, make_valid
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_engineering import (
    DEFAULT_BASEMENT_SETBACK_M,
    DEFAULT_COMPACTION_FACTOR,
    DEFAULT_CORE_MEP_RATIO,
    DEFAULT_FIRE_COVERAGE_MAX_M,
    DEFAULT_FLOOD_FREEBOARD_M,
    DEFAULT_GREEN_SHARE_NATURAL,
    DEFAULT_GREEN_SHARE_OVER_SLAB,
    DEFAULT_MAX_BASEMENT_LEVELS,
    DEFAULT_MAX_RETAINING_WALL_M,
    DEFAULT_ROAD_SAMPLE_STEP_M,
    DEFAULT_SOIL_COVER_DEPTH_M,
    UNDERGROUND_SPACE_REV,
    MunicipalCapacityStore,
    SpatialFieldSimulationStore,
    TerrainGradingStore,
    UndergroundSpaceStore,
    solve_municipal_capacity_and_nimby,
    solve_spatial_sponge_hydrology,
    solve_underground_space,
    solve_vertical_grading,
    solve_wind_ventilation_corridor,
)
from desktop.backend.harness_engineering.tool_pack import (
    _has_fire_station,
    _resolve_project_dem_path,
)
from desktop.backend.harness_figures import maybe_record_tool_figure
from desktop.backend.harness_planning import LEGAL_DISCLAIMER
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-engineering",
    tags=["harness-engineering"],
    dependencies=[Depends(verify_session_token)],
)

_DEM_PATH_ERROR_PREFIXES = (
    "DEM_PATH_TRAVERSAL",
    "DEM_PATH_SYMLINK_FORBIDDEN",
    "DEM_PATH_UNC_FORBIDDEN",
    "DEM_PATH_DRIVE_RELATIVE_FORBIDDEN",
    "DEM_PATH_HARDLINK_FORBIDDEN",
    "INVALID_DEM_PATH",
    "DEM_FILE_NOT_FOUND",
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VerticalGradingBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_boundary: dict[str, Any] | None = None
    pads: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    roads: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    dem_path: str | None = Field(default=None, max_length=512)
    elevation_points: list[dict[str, Any]] | dict[str, Any] | None = None
    dem_grid: dict[str, Any] | None = None
    design_flood_level_m: float | None = Field(default=None, ge=-500.0, le=9000.0, allow_inf_nan=False)
    flood_freeboard_m: float | None = Field(default=None, ge=0.0, le=20.0, allow_inf_nan=False)
    compaction_factor: float | None = Field(default=None, ge=0.5, le=2.0, allow_inf_nan=False)
    max_retaining_wall_m: float | None = Field(default=None, gt=0.0, le=50.0, allow_inf_nan=False)
    road_sample_step_m: float | None = Field(default=None, ge=1.0, le=200.0, allow_inf_nan=False)
    grid_cell_size_m: float | None = Field(default=None, gt=0.0, le=500.0, allow_inf_nan=False)
    title: str | None = Field(default=None, max_length=120)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class UndergroundSpaceBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_boundary: dict[str, Any] | None = None
    building_footprints: list[dict[str, Any]] | dict[str, Any] | None = None
    total_gfa_m2: float | None = Field(default=None, ge=0.0, le=1e9, allow_inf_nan=False)
    required_parking_spaces: float | None = Field(default=None, ge=0.0, le=1e7, allow_inf_nan=False)
    parking_per_100m2: float | None = Field(default=None, ge=0.0, le=50.0, allow_inf_nan=False)
    basement_setback_m: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    basement_footprint: dict[str, Any] | list[dict[str, Any]] | None = None
    protected_heritage_locks: list[dict[str, Any]] | dict[str, Any] | None = None
    water_blueline: list[dict[str, Any]] | dict[str, Any] | None = None
    core_mep_ratio: float | None = Field(default=None, ge=0.0, le=0.8, allow_inf_nan=False)
    max_basement_levels: StrictInt | None = Field(default=None, ge=1, le=4)
    soil_cover_depth_m: float | None = Field(default=None, ge=0.0, le=30.0, allow_inf_nan=False)
    soil_cover_credit_table: list[Any] | None = Field(default=None, max_length=20)
    green_share_natural: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    green_share_over_slab: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    min_green_ratio_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    civil_defense_ratio_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    tod_concourse: dict[str, Any] | None = None
    title: str | None = Field(default=None, max_length=120)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class SpatialHydrologyBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_boundary: dict[str, Any] | None = None
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    roads: list[dict[str, Any]] | dict[str, Any] | None = None
    dem_path: str | None = Field(default=None, max_length=512)
    elevation_points: list[dict[str, Any]] | dict[str, Any] | None = None
    dem_grid: dict[str, Any] | None = None
    subcatchments: list[dict[str, Any]] | dict[str, Any] | None = None
    lid_ratios: dict[str, Any] | None = None
    design_storm_mm: float | None = Field(default=None, gt=0.0, le=1000.0, allow_inf_nan=False)
    storm_duration_hr: float | None = Field(default=None, gt=0.0, le=72.0, allow_inf_nan=False)
    target_control_rate_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class WindVentilationBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_boundary: dict[str, Any] | None = None
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    wind_rose: list[dict[str, Any]] | None = Field(default=None, max_length=72)
    prevailing_wind_dir_deg: float | None = Field(default=None, ge=-360.0, le=720.0, allow_inf_nan=False)
    cell_size_m: float | None = Field(default=None, ge=5.0, le=500.0, allow_inf_nan=False)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class MunicipalCapacityBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    program_gfa_m2: dict[str, Any] | None = None
    climate_zone: str | None = Field(default=None, max_length=16)
    include_heating: StrictBool | None = None
    available_capacities: dict[str, Any] | None = None
    simultaneity_factor: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    facilities: list[dict[str, Any]] | None = Field(default=None, max_length=200)
    receptors: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    parcels: list[dict[str, Any]] | dict[str, Any] | None = None
    fire_coverage_max_m: float | None = Field(default=None, gt=0.0, le=50000.0, allow_inf_nan=False)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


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
    if any(msg.startswith(prefix) for prefix in _DEM_PATH_ERROR_PREFIXES):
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


def _finite_pos(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if (math.isfinite(fv) and fv > 0.0) else None


def _read_workspace_boundary_ro(engine, pid: str) -> dict[str, Any] | None:
    """Strictly read-only query of `main.boundary` (fallback `main.plots`) returning GeoJSON Polygon/MultiPolygon."""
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


def _read_workspace_buildings_ro(
    engine,
    pid: str,
    *,
    require_height: bool = False,
    limit: int = 300,
) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.buildings`."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "buildings"):
            return out
        cols = _table_columns(db, "buildings")
        if "geom" not in cols:
            return out
        id_c = "bldg_id" if "bldg_id" in cols else ("id" if "id" in cols else "rowid")
        h_c = "height_m" if "height_m" in cols else ("height" if "height" in cols else "NULL")
        fl_c = "floors" if "floors" in cols else ("floor" if "floor" in cols else "NULL")
        name_c = "name" if "name" in cols else "NULL"
        rows = db.execute(
            f"SELECT {id_c}, {name_c}, {h_c}, {fl_c}, ST_AsGeoJSON(geom) FROM main.buildings "
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
            [int(limit)],
        ).fetchall()
        for idx, (bid_raw, bname, h_raw, fl_raw, raw_gj) in enumerate(rows):
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            if not isinstance(gj, dict) or gj.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            h_val = _finite_pos(h_raw)
            fl_val = _finite_pos(fl_raw)
            if h_val is None and fl_val is not None:
                h_val = round(fl_val * 3.0, 3)
            if require_height and h_val is None:
                continue
            bid = f"ws_bldg_{bid_raw}" if bid_raw is not None else f"ws_bldg_{idx + 1}"
            rec: dict[str, Any] = {
                "id": bid,
                "name": str(bname) if (bname is not None and str(bname).strip()) else f"现状建筑 {bid_raw or idx + 1}",
                "geometry": gj,
            }
            if h_val is not None:
                rec["height_m"] = round(h_val, 3)
            if fl_val is not None:
                rec["floors"] = int(round(fl_val))
            out.append(rec)
    return out


def _read_workspace_roads_ro(engine, pid: str, *, limit: int = 300) -> list[dict[str, Any]]:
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
        lvl_c = "level" if "level" in cols else "NULL"
        fcls_c = "fclass" if "fclass" in cols else "NULL"
        rt_c = "road_type" if "road_type" in cols else "NULL"
        rows = db.execute(
            f"SELECT {id_c}, {name_c}, {lvl_c}, {fcls_c}, {rt_c}, ST_AsGeoJSON(geom) FROM main.roads "
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
            [int(limit)],
        ).fetchall()
        for idx, (rid_raw, rname, lvl, fcls, rtype, raw_gj) in enumerate(rows):
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            if not isinstance(gj, dict) or gj.get("type") not in ("LineString", "MultiLineString"):
                continue
            rid = f"road_{rid_raw}" if rid_raw is not None else f"road_{idx + 1}"
            road_cls = lvl if (lvl is not None and str(lvl).strip()) else (fcls or rtype)
            rec: dict[str, Any] = {
                "id": rid,
                "name": str(rname) if (rname is not None and str(rname).strip()) else rid,
                "geometry": gj,
            }
            if road_cls is not None and str(road_cls).strip():
                rec["road_class"] = road_cls
            out.append(rec)
    return out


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
            rows = db.execute(
                f'SELECT {sel_id}, {name_c}, ST_AsGeoJSON(geom) FROM main."{table_name}" '
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
                [int(limit)],
            ).fetchall()
            out: list[dict[str, Any]] = []
            for idx, (pid_raw, pname, raw_gj) in enumerate(rows):
                if not raw_gj:
                    continue
                try:
                    gj = json.loads(raw_gj)
                except Exception:
                    continue
                if not isinstance(gj, dict) or gj.get("type") not in ("Polygon", "MultiPolygon"):
                    continue
                item_id = f"{prefix}_{pid_raw}" if pid_raw is not None else f"{prefix}_{idx + 1}"
                out.append({
                    "id": item_id,
                    "name": str(pname) if (pname is not None and str(pname).strip()) else item_id,
                    "geometry": gj,
                })
            if out:
                return out
    return []


# ---------------------------------------------------------------------------
# 1. DEM Vertical Grading, Road Longitudinal Slope & Cut-Fill Earthwork
# ---------------------------------------------------------------------------


@router.post("/vertical-grading")
def post_vertical_grading(body: VerticalGradingBody) -> dict[str, Any]:
    flood_freeboard_m = DEFAULT_FLOOD_FREEBOARD_M if body.flood_freeboard_m is None else body.flood_freeboard_m
    compaction_factor = DEFAULT_COMPACTION_FACTOR if body.compaction_factor is None else body.compaction_factor
    max_retaining_wall_m = DEFAULT_MAX_RETAINING_WALL_M if body.max_retaining_wall_m is None else body.max_retaining_wall_m
    road_sample_step_m = DEFAULT_ROAD_SAMPLE_STEP_M if body.road_sample_step_m is None else body.road_sample_step_m

    with _project_locked(body.project_id) as (engine, pid, folder):
        parcel = body.parcel_boundary if body.parcel_boundary is not None else _read_workspace_boundary_ro(engine, pid)
        pads = body.pads if body.pads is not None else _read_workspace_buildings_ro(engine, pid, require_height=False)
        roads = body.roads if body.roads is not None else _read_workspace_roads_ro(engine, pid)

        try:
            dem_path_str, allowed_root = _resolve_project_dem_path(body.dem_path, folder)
            result = solve_vertical_grading(
                parcel,
                pads=pads,
                roads=roads,
                dem_path=dem_path_str,
                elevation_points=body.elevation_points,
                dem_grid=body.dem_grid,
                design_flood_level_m=body.design_flood_level_m,
                flood_freeboard_m=flood_freeboard_m,
                compaction_factor=compaction_factor,
                max_retaining_wall_m=max_retaining_wall_m,
                road_sample_step_m=road_sample_step_m,
                grid_cell_size_m=body.grid_cell_size_m,
                analysis_crs=body.analysis_crs or "auto",
                allowed_dem_root=allowed_root,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        saved_id: str | None = None
        fig: dict[str, Any] | None = None
        if body.persist and result.get("status") != "insufficient_data":
            try:
                saved = TerrainGradingStore(folder, pid).save_plan(
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    title=body.title,
                    project_version=_project_version_ro(engine, pid),
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["plan_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_terrain_vertical_grading",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "plan_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 2. Underground Garage Efficiency, Soil-Cover Green Discount, Civil Defense & TOD
# ---------------------------------------------------------------------------


@router.post("/underground-space")
def post_underground_space(body: UndergroundSpaceBody) -> dict[str, Any]:
    basement_setback_m = DEFAULT_BASEMENT_SETBACK_M if body.basement_setback_m is None else body.basement_setback_m
    core_mep_ratio = DEFAULT_CORE_MEP_RATIO if body.core_mep_ratio is None else body.core_mep_ratio
    max_basement_levels = DEFAULT_MAX_BASEMENT_LEVELS if body.max_basement_levels is None else body.max_basement_levels
    soil_cover_depth_m = DEFAULT_SOIL_COVER_DEPTH_M if body.soil_cover_depth_m is None else body.soil_cover_depth_m
    green_share_natural = DEFAULT_GREEN_SHARE_NATURAL if body.green_share_natural is None else body.green_share_natural
    green_share_over_slab = DEFAULT_GREEN_SHARE_OVER_SLAB if body.green_share_over_slab is None else body.green_share_over_slab

    with _project_locked(body.project_id) as (engine, pid, folder):
        parcel = body.parcel_boundary if body.parcel_boundary is not None else _read_workspace_boundary_ro(engine, pid)
        if parcel is None:
            return {
                "operator_rev": UNDERGROUND_SPACE_REV,
                "analysis_crs": None,
                "status": "insufficient_data",
                "overall_status": "insufficient_data",
                "reason_code": "MISSING_PARCEL_BOUNDARY",
                "missing_inputs": ["parcel_boundary"],
                "overlay_geojson": {"type": "FeatureCollection", "features": []},
                "disclaimer": LEGAL_DISCLAIMER,
                "project_id": pid,
                "study_id": None,
                "persisted": False,
                "figure": None,
            }

        buildings = (
            body.building_footprints
            if body.building_footprints is not None
            else _read_workspace_buildings_ro(engine, pid, require_height=False)
        )

        try:
            result = solve_underground_space(
                parcel,
                buildings,
                total_gfa_m2=body.total_gfa_m2,
                required_parking_spaces=body.required_parking_spaces,
                parking_per_100m2=body.parking_per_100m2,
                basement_setback_m=basement_setback_m,
                basement_footprint=body.basement_footprint,
                protected_heritage_locks=body.protected_heritage_locks,
                water_blueline=body.water_blueline,
                core_mep_ratio=core_mep_ratio,
                max_basement_levels=max_basement_levels,
                soil_cover_depth_m=soil_cover_depth_m,
                soil_cover_credit_table=body.soil_cover_credit_table,
                green_share_natural=green_share_natural,
                green_share_over_slab=green_share_over_slab,
                min_green_ratio_pct=body.min_green_ratio_pct,
                civil_defense_ratio_pct=body.civil_defense_ratio_pct,
                tod_concourse=body.tod_concourse,
                project_dir=folder,
                project_id=pid,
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
                saved = UndergroundSpaceStore(folder, pid).save_study(
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    title=body.title,
                    project_version=_project_version_ro(engine, pid),
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["study_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_underground_space_and_green_discount",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "study_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 3. True Spatial-Field Multi-Subcatchment Hydrology & D8 Inundation Hotspots
# ---------------------------------------------------------------------------


@router.post("/spatial-hydrology")
def post_spatial_hydrology(body: SpatialHydrologyBody) -> dict[str, Any]:
    design_storm_mm = 80.0 if body.design_storm_mm is None else body.design_storm_mm
    storm_duration_hr = 2.0 if body.storm_duration_hr is None else body.storm_duration_hr
    target_control_rate_pct = 75.0 if body.target_control_rate_pct is None else body.target_control_rate_pct

    with _project_locked(body.project_id) as (engine, pid, folder):
        parcel = body.parcel_boundary if body.parcel_boundary is not None else _read_workspace_boundary_ro(engine, pid)
        buildings = (
            body.buildings
            if body.buildings is not None
            else _read_workspace_buildings_ro(engine, pid, require_height=False)
        )
        roads = body.roads if body.roads is not None else _read_workspace_roads_ro(engine, pid)

        try:
            dem_path_str, allowed_root = _resolve_project_dem_path(body.dem_path, folder)
            result = solve_spatial_sponge_hydrology(
                parcel,
                buildings=buildings,
                roads=roads,
                dem_path=dem_path_str,
                elevation_points=body.elevation_points,
                dem_grid=body.dem_grid,
                subcatchments=body.subcatchments,
                lid_ratios=body.lid_ratios,
                design_storm_mm=design_storm_mm,
                storm_duration_hr=storm_duration_hr,
                target_control_rate_pct=target_control_rate_pct,
                analysis_crs=body.analysis_crs or "auto",
                allowed_root=allowed_root,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            _raise_for_value_error(exc)

        saved_id: str | None = None
        fig: dict[str, Any] | None = None
        if body.persist and result.get("status") != "insufficient_data":
            try:
                saved = SpatialFieldSimulationStore(folder, pid).save_simulation(
                    simulation_kind="spatial_hydrology",
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    project_version=_project_version_ro(engine, pid),
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["simulation_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="simulate_spatial_sponge_inundation",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "simulation_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 4. Prevailing-Wind Frontal Area Index (FAI) & LCP Ventilation Corridors
# ---------------------------------------------------------------------------


@router.post("/wind-ventilation")
def post_wind_ventilation(body: WindVentilationBody) -> dict[str, Any]:
    cell_size_m = 50.0 if body.cell_size_m is None else body.cell_size_m

    with _project_locked(body.project_id) as (engine, pid, folder):
        parcel = body.parcel_boundary if body.parcel_boundary is not None else _read_workspace_boundary_ro(engine, pid)
        buildings = (
            body.buildings
            if body.buildings is not None
            else _read_workspace_buildings_ro(engine, pid, require_height=True)
        )

        try:
            result = solve_wind_ventilation_corridor(
                buildings,
                parcel_boundary=parcel,
                wind_rose=body.wind_rose,
                prevailing_wind_dir_deg=body.prevailing_wind_dir_deg,
                cell_size_m=cell_size_m,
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
                saved = SpatialFieldSimulationStore(folder, pid).save_simulation(
                    simulation_kind="wind_ventilation",
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    project_version=_project_version_ro(engine, pid),
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["simulation_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="simulate_wind_ventilation_fai",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "simulation_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }


# ---------------------------------------------------------------------------
# 5. Municipal Engineering Utilities Capacity Balance & NIMBY Siting Audit
# ---------------------------------------------------------------------------


@router.post("/municipal-capacity")
def post_municipal_capacity(body: MunicipalCapacityBody) -> dict[str, Any]:
    simultaneity_factor = 0.75 if body.simultaneity_factor is None else body.simultaneity_factor
    fire_coverage_max_m = DEFAULT_FIRE_COVERAGE_MAX_M if body.fire_coverage_max_m is None else body.fire_coverage_max_m

    with _project_locked(body.project_id) as (engine, pid, folder):
        parcels = body.parcels
        if parcels is None and _has_fire_station(body.facilities):
            parcels = _read_workspace_parcels_ro(engine, pid)

        try:
            result = solve_municipal_capacity_and_nimby(
                body.program_gfa_m2,
                climate_zone=body.climate_zone,
                include_heating=body.include_heating,
                available_capacities=body.available_capacities,
                simultaneity_factor=simultaneity_factor,
                facilities=body.facilities,
                receptors=body.receptors,
                parcels=parcels,
                fire_coverage_max_m=fire_coverage_max_m,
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
                saved = MunicipalCapacityStore(folder, pid).save_audit(
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    project_version=_project_version_ro(engine, pid),
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            saved_id = saved["audit_id"]
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="audit_municipal_capacity_and_nimby",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=saved_id,
                origin="human",
            )

        return {
            **result,
            "project_id": pid,
            "audit_id": saved_id,
            "persisted": bool(saved_id),
            "figure": fig,
        }
