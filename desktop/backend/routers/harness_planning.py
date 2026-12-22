"""L4 Statutory Planning Solvers Router (`/api/v1/harness-planning`).

Endpoints:
- POST /api/v1/harness-planning/sunlight-fire
- POST /api/v1/harness-planning/three-lines
- POST /api/v1/harness-planning/district-fabric
- POST /api/v1/harness-planning/rural-village
- GET  /api/v1/harness-planning/rural-village/plans

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strictly READ-ONLY on `workspace.duckdb` (SELECT-only under project locks).
- All receipts & rural village plans persist exclusively inside `<project_dir>/harness-proposals.duckdb`
  using `_DB_LOCK` and `_DB_CONFIG`.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from shapely.ops import unary_union

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_figures import maybe_record_tool_figure
from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    PlanningReceiptStore,
    RuralVillagePlanStore,
    extract_geometries,
    solve_district_fabric,
    solve_rural_village_plan,
    solve_sunlight_and_fire,
    solve_three_lines_compliance,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-planning",
    tags=["harness-planning"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SunlightFireBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    buildings: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    parcel_boundary: dict[str, Any] | None = None
    include_workspace_buildings: StrictBool = True
    standard_day: Literal["dahan", "dongzhi"] | None = None
    climate_zone: Literal["I", "II", "III", "IV", "V", "VI", "VII"] | None = None
    required_hours: float | None = Field(default=None, ge=0.0, le=12.0)
    step_minutes: int = Field(default=15, ge=5, le=60)
    sill_height_m: float = Field(default=0.0, ge=0.0, le=3.0)
    fire_lane_width_m: float | None = Field(default=None, ge=0.0, le=100.0)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class ThreeLinesBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcels: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    project_type: Literal["urban_construction", "rural_village", "linear_infrastructure"] = "urban_construction"
    redline_layers: dict[str, Any] = Field(default_factory=dict)
    surrounding_landuse: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    include_workspace_context: StrictBool = True
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class DistrictFabricBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcels: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    buildings: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)
    roads: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    view_corridor: dict[str, Any] | None = None
    population: float | None = Field(default=None, gt=0.0, le=10_000_000.0)
    provided_facilities: dict[str, Any] | None = None
    proposed_parking_spaces: int | None = Field(default=None, ge=0, le=1_000_000)
    parking_rates: dict[str, float] | None = None
    auto_mode_share: float = Field(default=0.30, ge=0.05, le=0.95)
    include_workspace_context: StrictBool = True
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class RuralVillageBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    village_name: str = Field(min_length=1, max_length=120)
    village_category: Literal["jiju_tisheng", "chengjiao_ronghe", "tese_baohu", "banqian_chebing"]
    village_boundary: dict[str, Any] | None = None
    homesteads: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)
    homestead_cap_m2: float = Field(default=160.0, ge=80.0, le=240.0)
    max_floors: int = Field(default=3, ge=1, le=6)
    max_height_m: float | None = Field(default=None, gt=0.0, le=30.0)
    occupied_farmland_m2: float | None = Field(default=None, ge=0.0)
    supplemented_farmland_m2: float | None = Field(default=None, ge=0.0)
    occupied_permanent_farmland_m2: float = Field(default=0.0, ge=0.0)
    collective_commercial_parcels: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    collective_commercial_area_m2: float | None = Field(default=None, ge=0.0)
    collective_commercial_max_ratio_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    heritage_preserved: StrictBool | None = None
    heritage_demolition_count: int = Field(default=0, ge=0, le=10000)
    facilities_checklist: dict[str, bool] | None = None
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: int | None = Field(default=None, ge=0)
    persist: StrictBool = True
    register_tree: StrictBool = False
    analysis_crs: str | None = Field(default=None, max_length=32)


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


def _wgs_bbox_from_items(items: list[dict[str, Any]], *, pad_deg: float = 0.003) -> tuple[float, float, float, float] | None:
    geoms = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            geoms.extend(extract_geometries(item.get("geometry", item)))
        except _GEOM_ERRORS:
            continue
    if not geoms:
        return None
    u = unary_union(geoms)
    minx, miny, maxx, maxy = u.bounds
    return (minx - pad_deg, miny - pad_deg, maxx + pad_deg, maxy + pad_deg)


def _read_workspace_buildings(
    engine,
    pid: str,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    exclude_ids: set[str] | None = None,
    role: str = "context",
    limit: int = 250,
) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.buildings` from workspace.duckdb."""
    conn = engine._get_connection(pid)
    excluded = exclude_ids or set()
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "buildings"):
            return out
        cols = _table_columns(db, "buildings")
        if "geom" not in cols:
            return out
        id_col = "bldg_id" if "bldg_id" in cols else "rowid"
        h_col = "height_m" if "height_m" in cols else "NULL"
        f_col = "floor" if "floor" in cols else "NULL"
        if bbox is not None:
            sql = (
                f"SELECT {id_col}, {h_col}, {f_col}, ST_AsGeoJSON(geom) FROM main.buildings "
                f"WHERE geom IS NOT NULL AND ST_IsValid(geom) "
                f"AND ST_Intersects(geom, ST_MakeEnvelope(?, ?, ?, ?)) LIMIT ?"
            )
            rows = db.execute(sql, [bbox[0], bbox[1], bbox[2], bbox[3], int(limit)]).fetchall()
        else:
            sql = (
                f"SELECT {id_col}, {h_col}, {f_col}, ST_AsGeoJSON(geom) FROM main.buildings "
                f"WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?"
            )
            rows = db.execute(sql, [int(limit)]).fetchall()
        for bid, hm, fl, raw_gj in rows:
            if not raw_gj:
                continue
            bid_str = f"ws_bldg_{bid}"
            if bid_str in excluded or str(bid) in excluded:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            out.append({
                "building_id": bid_str,
                "name": f"现状建筑 {bid}",
                "geometry": gj,
                "height_m": hm,
                "floors": fl,
                "role": role,
                "is_residential": role == "proposed",
            })
    return out


def _read_workspace_plots(engine, pid: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.plots` (+ optional `plot_massing_schemes`) from workspace.duckdb."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "plots"):
            return out
        pcols = _table_columns(db, "plots")
        if "geom" not in pcols or "plot_id" not in pcols:
            return out
        schemes: dict[str, dict[str, Any]] = {}
        if _table_exists(db, "plot_massing_schemes"):
            scols = _table_columns(db, "plot_massing_schemes")
            if "plot_id" in scols:
                lu_c = "landuse_code" if "landuse_code" in scols else "NULL"
                far_c = "target_far" if "target_far" in scols else "NULL"
                bcr_c = "target_bcr" if "target_bcr" in scols else "NULL"
                h_c = "height_m" if "height_m" in scols else "NULL"
                for sr in db.execute(f"SELECT plot_id, {lu_c}, {far_c}, {bcr_c}, {h_c} FROM main.plot_massing_schemes").fetchall():
                    schemes[str(sr[0])] = {
                        "landuse_code": sr[1],
                        "far": sr[2],
                        "bcr": sr[3],
                        "height_m": sr[4],
                    }
        name_c = "name" if "name" in pcols else "CAST(plot_id AS VARCHAR)"
        rows = db.execute(
            f"SELECT plot_id, {name_c}, ST_AsGeoJSON(geom) FROM main.plots "
            f"WHERE geom IS NOT NULL AND ST_IsValid(geom) ORDER BY plot_id LIMIT ?",
            [int(limit)],
        ).fetchall()
        for plot_id, name, raw_gj in rows:
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            sch = schemes.get(str(plot_id)) or {}
            bcr_raw = sch.get("bcr")
            density_pct = (
                round(float(bcr_raw) * 100.0, 2)
                if (isinstance(bcr_raw, (int, float)) and bcr_raw <= 1.0)
                else bcr_raw
            )
            out.append({
                "parcel_id": f"plot_{plot_id}",
                "name": str(name or f"地块 {plot_id}"),
                "geometry": gj,
                "landuse_code": sch.get("landuse_code") or "",
                "far": sch.get("far"),
                "building_density_pct": density_pct,
                "height_m": sch.get("height_m"),
            })
    return out


def _read_workspace_redline_layers(engine, pid: str) -> dict[str, Any]:
    """Strictly read-only lookup for explicit statutory redline tables in workspace.duckdb.

    NEVER substitutes generic `boundary` or `landuse` as statutory redlines: if a statutory
    table does not exist, returns `None` for that key so the solver honestly returns
    `insufficient_data`.
    """
    conn = engine._get_connection(pid)
    found: dict[str, Any] = {}
    with closing(conn.cursor()) as db:
        for key in ("permanent_farmland", "ecological_redline", "urban_development_boundary"):
            if not _table_exists(db, key):
                continue
            cols = _table_columns(db, key)
            if "geom" not in cols:
                continue
            rows = db.execute(
                f"SELECT ST_AsGeoJSON(geom) FROM main.\"{key}\" WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 500"
            ).fetchall()
            feats = []
            for (raw_gj,) in rows:
                if not raw_gj:
                    continue
                try:
                    feats.append({"type": "Feature", "geometry": json.loads(raw_gj), "properties": {"layer": key}})
                except Exception:
                    continue
            if feats:
                found[key] = {"type": "FeatureCollection", "features": feats}
    return found


def _read_workspace_surrounding_landuse(
    engine,
    pid: str,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    limit: int = 250,
) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.landuse` from workspace.duckdb."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "landuse"):
            return out
        cols = _table_columns(db, "landuse")
        if "geom" not in cols:
            return out
        id_c = "lu_id" if "lu_id" in cols else "rowid"
        code_c = "gb_code" if "gb_code" in cols else ("lu_type" if "lu_type" in cols else "NULL")
        if bbox is not None:
            rows = db.execute(
                f"SELECT {id_c}, {code_c}, ST_AsGeoJSON(geom) FROM main.landuse "
                f"WHERE geom IS NOT NULL AND ST_IsValid(geom) "
                f"AND ST_Intersects(geom, ST_MakeEnvelope(?, ?, ?, ?)) LIMIT ?",
                [bbox[0], bbox[1], bbox[2], bbox[3], int(limit)],
            ).fetchall()
        else:
            rows = db.execute(
                f"SELECT {id_c}, {code_c}, ST_AsGeoJSON(geom) FROM main.landuse "
                f"WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
                [int(limit)],
            ).fetchall()
        for lid, code, raw_gj in rows:
            if not raw_gj or not code:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            out.append({
                "parcel_id": f"ws_lu_{lid}",
                "landuse_code": str(code),
                "geometry": gj,
            })
    return out


def _read_workspace_roads(
    engine,
    pid: str,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    limit: int = 300,
) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.roads` from workspace.duckdb."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "roads"):
            return out
        cols = _table_columns(db, "roads")
        if "geom" not in cols:
            return out
        if bbox is not None:
            rows = db.execute(
                "SELECT ST_AsGeoJSON(geom) FROM main.roads "
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) "
                "AND ST_Intersects(geom, ST_MakeEnvelope(?, ?, ?, ?)) LIMIT ?",
                [bbox[0], bbox[1], bbox[2], bbox[3], int(limit)],
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT ST_AsGeoJSON(geom) FROM main.roads "
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
                [int(limit)],
            ).fetchall()
        for (raw_gj,) in rows:
            if not raw_gj:
                continue
            try:
                out.append(json.loads(raw_gj))
            except Exception:
                continue
    return out


# ---------------------------------------------------------------------------
# 1. Sunlight / Daylight & Fire Separation (GB 50180 + GB 50016)
# ---------------------------------------------------------------------------

@router.post("/sunlight-fire")
def post_sunlight_fire(body: SunlightFireBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        proposed = list(body.buildings)
        context_bldgs: list[dict[str, Any]] = []
        if body.include_workspace_buildings:
            if proposed:
                bbox = _wgs_bbox_from_items(proposed, pad_deg=0.003)
                excl = {
                    str(b.get("building_id") or b.get("id") or "")
                    for b in proposed
                    if isinstance(b, dict)
                }
                if bbox is not None:
                    context_bldgs = _read_workspace_buildings(
                        engine, pid, bbox=bbox, exclude_ids=excl, role="context"
                    )
            else:
                proposed = _read_workspace_buildings(engine, pid, role="proposed")

        try:
            result = solve_sunlight_and_fire(
                proposed,
                context_buildings=context_bldgs,
                parcel_boundary=body.parcel_boundary,
                standard_day=body.standard_day,
                climate_zone=body.climate_zone,
                required_hours=body.required_hours,
                step_minutes=body.step_minutes,
                sill_height_m=body.sill_height_m,
                fire_lane_width_m=body.fire_lane_width_m,
                analysis_crs=body.analysis_crs,
            )
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                rec = PlanningReceiptStore(folder, pid).save_receipt(
                    solver_kind="sunlight_fire",
                    operator_rev=result["operator_rev"],
                    status=result["status"],
                    reason_code=result["reason_code"],
                    analysis_crs=result["analysis_crs"],
                    summary={
                        "site_latitude_deg": result["site_latitude_deg"],
                        "standard_day": result["standard_day"],
                        "required_hours": result["required_hours"],
                        "min_sunshine_hours": result["sunlight"]["min_sunshine_hours"],
                        "fire_violation_count": result["fire_separation"]["violation_count"],
                        "fire_lane_status": result["fire_lane"]["status"],
                    },
                )
                result = {**rec, **result}
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="check_sunlight_and_fire",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig
        return result


# ---------------------------------------------------------------------------
# 2. Three-Lines ('三区三线') & Territorial Land-Use Compatibility
# ---------------------------------------------------------------------------

@router.post("/three-lines")
def post_three_lines(body: ThreeLinesBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        parcels = list(body.parcels)
        redlines = dict(body.redline_layers or {})
        surrounding = list(body.surrounding_landuse)

        if body.include_workspace_context:
            if not parcels:
                parcels = _read_workspace_plots(engine, pid)
            ws_redlines = _read_workspace_redline_layers(engine, pid)
            for k, v in ws_redlines.items():
                if not redlines.get(k):
                    redlines[k] = v
            bbox = _wgs_bbox_from_items(parcels, pad_deg=0.002)
            if bbox is not None:
                surrounding.extend(_read_workspace_surrounding_landuse(engine, pid, bbox=bbox))

        try:
            result = solve_three_lines_compliance(
                parcels,
                redline_layers=redlines,
                surrounding_landuse=surrounding,
                project_type=body.project_type,
                analysis_crs=body.analysis_crs,
            )
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                rec = PlanningReceiptStore(folder, pid).save_receipt(
                    solver_kind="three_lines",
                    operator_rev=result["operator_rev"],
                    status=result["status"],
                    reason_code=result["reason_code"],
                    analysis_crs=result["analysis_crs"],
                    summary={
                        "parcel_count": result["parcel_count"],
                        "redline_overlap_m2": result["redline_overlap_m2"],
                        "permanent_farmland": result["checks"]["permanent_farmland"]["status"],
                        "ecological_redline": result["checks"]["ecological_redline"]["status"],
                        "urban_development_boundary": result["checks"]["urban_development_boundary"]["status"],
                        "landuse_conflict_count": result["landuse_compatibility"]["conflict_count"],
                    },
                )
                result = {**rec, **result}
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="check_three_lines_compliance",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig
        return result


# ---------------------------------------------------------------------------
# 3. Multi-Parcel District Urban Design Fabric & Capacity
# ---------------------------------------------------------------------------

@router.post("/district-fabric")
def post_district_fabric(body: DistrictFabricBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        parcels = list(body.parcels)
        buildings = list(body.buildings)
        roads = list(body.roads)

        if body.include_workspace_context:
            if not parcels:
                parcels = _read_workspace_plots(engine, pid)
            bbox = _wgs_bbox_from_items(parcels + buildings, pad_deg=0.002)
            if not roads and bbox is not None:
                roads = _read_workspace_roads(engine, pid, bbox=bbox)

        try:
            result = solve_district_fabric(
                parcels,
                buildings=buildings,
                roads=roads,
                view_corridor=body.view_corridor,
                population=body.population,
                provided_facilities=body.provided_facilities,
                proposed_parking_spaces=body.proposed_parking_spaces,
                parking_rates=body.parking_rates,
                auto_mode_share=body.auto_mode_share,
                analysis_crs=body.analysis_crs,
            )
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                rec = PlanningReceiptStore(folder, pid).save_receipt(
                    solver_kind="district_fabric",
                    operator_rev=result["operator_rev"],
                    status=result["status"],
                    reason_code=result["reason_code"],
                    analysis_crs=result["analysis_crs"],
                    summary={
                        "parcel_count": result["summary"]["parcel_count"],
                        "total_gfa_m2": result["summary"]["total_gfa_m2"],
                        "weighted_far": result["summary"]["weighted_far"],
                        "street_wall_ratio": result["street_wall"]["continuity_ratio"],
                        "view_corridor_status": result["view_corridor"]["status"],
                        "spaces_required": result["transport"]["spaces_required"],
                        "public_facilities_status": result["public_facilities"]["status"],
                    },
                )
                result = {**rec, **result}
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="check_district_fabric",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig
        return result


# ---------------------------------------------------------------------------
# 4. Rural & Village Planning ('多规合一' 实用性村庄规划)
# ---------------------------------------------------------------------------

@router.post("/rural-village")
def post_rural_village(body: RuralVillageBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            result = solve_rural_village_plan(
                village_name=body.village_name,
                village_category=body.village_category,
                village_boundary=body.village_boundary,
                homesteads=body.homesteads,
                homestead_cap_m2=body.homestead_cap_m2,
                max_floors=body.max_floors,
                max_height_m=body.max_height_m,
                occupied_farmland_m2=body.occupied_farmland_m2,
                supplemented_farmland_m2=body.supplemented_farmland_m2,
                occupied_permanent_farmland_m2=body.occupied_permanent_farmland_m2,
                collective_commercial_parcels=body.collective_commercial_parcels,
                collective_commercial_area_m2=body.collective_commercial_area_m2,
                collective_commercial_max_ratio_pct=body.collective_commercial_max_ratio_pct,
                heritage_preserved=body.heritage_preserved,
                heritage_demolition_count=body.heritage_demolition_count,
                facilities_checklist=body.facilities_checklist,
                analysis_crs=body.analysis_crs,
            )
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                saved = RuralVillagePlanStore(folder, pid).save_plan(
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    boundary_revision=body.boundary_revision,
                    project_version=body.project_version,
                    register_tree=body.register_tree,
                )
                result = {**saved, **result}
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_rural_village_plan",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                title_override=f"村庄规划评估 · {body.village_name}",
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig
        return result


@router.get("/rural-village/plans")
def get_rural_village_plans(
    project_id: str,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            items = RuralVillagePlanStore(folder, pid).list_plans(limit=limit)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        return {
            "project_id": pid,
            "items": items,
            "disclaimer": LEGAL_DISCLAIMER,
        }
