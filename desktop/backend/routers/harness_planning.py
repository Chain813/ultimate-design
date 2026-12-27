"""L4/L6-A/L6-B Statutory Planning & Global Regulations Router (`/api/v1/harness-planning`).

Endpoints (14 routes):
- POST /api/v1/harness-planning/sunlight-fire
- POST /api/v1/harness-planning/three-lines
- POST /api/v1/harness-planning/district-fabric
- POST /api/v1/harness-planning/rural-village
- GET  /api/v1/harness-planning/rural-village/plans
- GET  /api/v1/harness-planning/regulations/packs
- POST /api/v1/harness-planning/regulations/profile
- POST /api/v1/harness-planning/regulations/evaluate
- GET  /api/v1/harness-planning/conditions
- POST /api/v1/harness-planning/conditions/extract
- POST /api/v1/harness-planning/conditions/lock          (Human UI Action ONLY)
- POST /api/v1/harness-planning/conditions/unlock        (Human UI Action ONLY)
- POST /api/v1/harness-planning/context-buildings/override
- POST /api/v1/harness-planning/rural-consolidation

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strictly READ-ONLY on `workspace.duckdb` and `project-materials.duckdb`.
- All receipts, regulation profiles, planning conditions ledger rows, context overrides & rural plans
  persist exclusively inside `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` and `_DB_CONFIG`.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import math
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from shapely.ops import unary_union

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_figures import maybe_record_tool_figure
from desktop.backend.harness_planning import (
    ContextBuildingOverrideStore,
    LEGAL_DISCLAIMER,
    LocalRegulationProfileStore,
    PlanningConditionsLedgerStore,
    PlanningReceiptStore,
    RuralConsolidationStore,
    RuralVillagePlanStore,
    evaluate_global_regulations,
    expand_context_overrides_map,
    extract_conditions_from_project_materials,
    extract_geometries,
    list_global_regulation_packs,
    load_global_regulation_pack,
    recommend_global_pack,
    resolve_effective_planning_conditions,
    solve_district_fabric,
    solve_rural_consolidation,
    solve_rural_village_plan,
    solve_sunlight_and_fire,
    solve_three_lines_compliance,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError, parse_store_limit
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-planning",
    tags=["harness-planning"],
    dependencies=[Depends(verify_session_token)],
)


FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SunlightFireBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    buildings: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    parcel_boundary: dict[str, Any] | None = None
    include_workspace_buildings: StrictBool = True
    standard_day: Literal["dahan", "dongzhi", "winter_solstice_north", "winter_solstice_south", "equinox"] | None = None
    climate_zone: Literal["I", "II", "III", "IV", "V", "VI", "VII"] | None = None
    required_hours: float | None = Field(default=None, ge=0.0, le=12.0, allow_inf_nan=False)
    step_minutes: StrictInt = Field(default=15, ge=5, le=60)
    sill_height_m: float = Field(default=0.0, ge=0.0, le=3.0, allow_inf_nan=False)
    fire_lane_width_m: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    untagged_context_policy: Literal["conservative_residential", "require_verified_use"] = "conservative_residential"
    is_old_city_renewal: StrictBool = False
    check_offsite_impact: StrictBool = True
    check_fire_rescue_pad: StrictBool = True
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class RegulationProfileBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    pack_id: str = Field(min_length=2, max_length=64)
    custom_overrides: dict[str, Any] | None = None


class GlobalRegulationEvaluateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    pack_id: str | None = Field(default=None, min_length=2, max_length=64)
    source: Literal["last_massing", "workspace_buildings", "saved_study", "scene_ir"] | None = None
    study_id: str | None = Field(default=None, min_length=1, max_length=128)
    scene_id: str | None = Field(default=None, min_length=1, max_length=128)
    selected_variant: Literal["A", "B"] | None = None
    parcel_boundary: dict[str, Any] | None = None
    buildings: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    roads: list[dict[str, Any]] | dict[str, Any] | None = None
    water_geoms: list[dict[str, Any]] | dict[str, Any] | None = None
    slope_geoms: list[dict[str, Any]] | dict[str, Any] | None = None
    open_spaces: list[dict[str, Any]] | dict[str, Any] | None = None
    front_road_width_m: float | None = Field(default=None, gt=0.0, le=200.0, allow_inf_nan=False)
    surface_areas_m2: dict[str, FiniteFloat] | None = None
    exempt_gfa_m2: float | None = Field(default=None, ge=0.0, le=10_000_000.0, allow_inf_nan=False)
    pops_area_m2: float | None = Field(default=None, ge=0.0, le=10_000_000.0, allow_inf_nan=False)
    arcade_frontage_ratio_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    slope_height_m: float | None = Field(default=None, ge=0.0, le=1000.0, allow_inf_nan=False)
    custom_overrides: dict[str, Any] | None = None
    persist: StrictBool = True


class ConditionsExtractBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    material_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] | None = Field(
        default=None,
        max_length=50,
    )
    save_draft: StrictBool = True


class ConditionsLockBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    conditions: dict[str, Any]
    provenance: list[dict[str, Any]] = Field(default_factory=list, max_length=300)
    note: str | None = Field(default=None, max_length=500)


class ConditionsUnlockBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    note: str | None = Field(default=None, max_length=500)


class ContextBuildingOverrideItemBody(StrictBody):
    building_id: str = Field(min_length=1, max_length=96)
    sensitivity: Literal["residential", "special_sensitive", "commercial_exempt"]
    note: str | None = Field(default=None, max_length=500)


class ContextBuildingOverridesBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    overrides: list[ContextBuildingOverrideItemBody] = Field(min_length=1, max_length=500)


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
    population: float | None = Field(default=None, gt=0.0, le=10_000_000.0, allow_inf_nan=False)
    provided_facilities: dict[str, Any] | None = None
    proposed_parking_spaces: StrictInt | None = Field(default=None, ge=0, le=1_000_000)
    parking_rates: dict[str, FiniteFloat] | None = None
    auto_mode_share: float = Field(default=0.30, ge=0.05, le=0.95, allow_inf_nan=False)
    include_workspace_context: StrictBool = True
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class RuralVillageBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    village_name: str = Field(min_length=1, max_length=120)
    village_category: Literal["jiju_tisheng", "chengjiao_ronghe", "tese_baohu", "banqian_chebing"]
    village_boundary: dict[str, Any] | None = None
    homesteads: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)
    homestead_cap_m2: float = Field(default=160.0, ge=80.0, le=240.0, allow_inf_nan=False)
    max_floors: StrictInt = Field(default=3, ge=1, le=6)
    max_height_m: float | None = Field(default=None, gt=0.0, le=30.0, allow_inf_nan=False)
    occupied_farmland_m2: float | None = Field(default=None, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    supplemented_farmland_m2: float | None = Field(default=None, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    occupied_permanent_farmland_m2: float = Field(default=0.0, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    collective_commercial_parcels: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    collective_commercial_area_m2: float | None = Field(default=None, ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    collective_commercial_max_ratio_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    heritage_preserved: StrictBool | None = None
    heritage_demolition_count: StrictInt = Field(default=0, ge=0, le=10000)
    facilities_checklist: dict[str, StrictBool] | None = None
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: StrictInt | None = Field(default=None, ge=0, le=2**63 - 1)
    persist: StrictBool = True
    register_tree: StrictBool = False
    analysis_crs: str | None = Field(default=None, max_length=32)


class RuralConsolidationBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    village_name: str | None = Field(default=None, min_length=1, max_length=120)
    existing_farmland_patches: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    consolidated_farmland_patches: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    agri_roads_or_canals: list[dict[str, Any]] | dict[str, Any] | None = None
    occupied_farmland_records: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    supplemented_farmland_records: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    tractor_access_radius_m: float | None = Field(default=None, gt=0.0, le=5000.0, allow_inf_nan=False)
    idle_homesteads: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    reclamation_yield_ratio: float | None = Field(default=None, ge=0.60, le=0.95, allow_inf_nan=False)
    village_self_retained_quota_m2: float | None = Field(default=None, ge=0.0, le=100_000_000.0, allow_inf_nan=False)
    point_supply_allocations: list[dict[str, Any]] | None = Field(default=None, max_length=200)
    proposed_sites: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    flood_inundation_zones: list[dict[str, Any]] | dict[str, Any] | None = None
    geohazard_zones: list[dict[str, Any]] | dict[str, Any] | None = None
    geohazard_buffer_m: float | None = Field(default=None, ge=0.0, le=1000.0, allow_inf_nan=False)
    steep_slope_gt25_zones: list[dict[str, Any]] | dict[str, Any] | None = None
    permanent_population: float | None = Field(default=None, gt=0.0, le=1_000_000.0, allow_inf_nan=False)
    elderly_65_plus_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    holiday_peak_population: float | None = Field(default=None, ge=0.0, le=5_000_000.0, allow_inf_nan=False)
    distance_to_township_km: float | None = Field(default=None, ge=0.0, le=500.0, allow_inf_nan=False)
    provided_facilities: dict[str, Any] | None = None
    water_l_per_capita_day: float | None = Field(default=None, gt=0.0, le=1000.0, allow_inf_nan=False)
    sewage_discharge_coeff: float | None = Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    parking_spaces_per_100_peak_pop: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    boundary_revision: str | None = Field(default=None, max_length=64)
    project_version: StrictInt | None = Field(default=None, ge=0, le=2**63 - 1)
    note: str | None = Field(default=None, max_length=500)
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
            rec: dict[str, Any] = {
                "building_id": bid_str,
                "name": f"现状建筑 {bid}",
                "geometry": gj,
                "height_m": hm,
                "floors": fl,
                "role": role,
                "use_verified": role == "proposed",
            }
            if role == "proposed":
                rec["is_residential"] = True
            out.append(rec)
    return out


def _read_workspace_boundary_geom(engine, pid: str) -> dict[str, Any] | None:
    """Strictly read-only lookup of first valid polygon in `main.boundary`."""
    conn = engine._get_connection(pid)
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "boundary"):
            return None
        if "geom" not in _table_columns(db, "boundary"):
            return None
        row = db.execute(
            "SELECT ST_AsGeoJSON(geom) FROM main.boundary WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 1"
        ).fetchone()
        if row and row[0]:
            try:
                return json.loads(row[0])
            except Exception:
                return None
    return None


def _read_workspace_water(
    engine,
    pid: str,
    *,
    bbox: tuple[float, float, float, float] | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Strictly read-only query of optional `main.water` from workspace.duckdb."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "water"):
            return out
        if "geom" not in _table_columns(db, "water"):
            return out
        if bbox is not None:
            rows = db.execute(
                "SELECT ST_AsGeoJSON(geom) FROM main.water "
                "WHERE geom IS NOT NULL AND ST_IsValid(geom) "
                "AND ST_Intersects(geom, ST_MakeEnvelope(?, ?, ?, ?)) LIMIT ?",
                [bbox[0], bbox[1], bbox[2], bbox[3], int(limit)],
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT ST_AsGeoJSON(geom) FROM main.water WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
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


def _read_workspace_site_centroid_and_codes(
    engine,
    pid: str,
    *,
    fallback_geoms: list[Any] | None = None,
) -> tuple[float | None, float | None, str | None, str | None]:
    """Strictly read-only lookup of (lon, lat, province_code, country_code) for global pack auto-recommendation."""
    lon: float | None = None
    lat: float | None = None
    province_code: str | None = None
    country_code: str | None = None

    geoms: list[Any] = []
    for raw_g in fallback_geoms or []:
        if raw_g is None:
            continue
        try:
            geoms.extend(extract_geometries(raw_g))
        except _GEOM_ERRORS:
            continue

    conn = engine._get_connection(pid)
    with closing(conn.cursor()) as db:
        if not geoms:
            for tbl in ("boundary", "plots", "buildings"):
                if not _table_exists(db, tbl) or "geom" not in _table_columns(db, tbl):
                    continue
                rows = db.execute(
                    f'SELECT ST_AsGeoJSON(geom) FROM main."{tbl}" WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT 20'
                ).fetchall()
                for (raw_gj,) in rows:
                    if not raw_gj:
                        continue
                    try:
                        geoms.extend(extract_geometries(json.loads(raw_gj)))
                    except Exception:
                        continue
                if geoms:
                    break

        if _table_exists(db, "stage_bus"):
            sb_cols = _table_columns(db, "stage_bus")
            if {"stage_code", "key", "payload_json"} <= sb_cols:
                rows = db.execute(
                    "SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key IN ('site_info', 'project_info') LIMIT 4"
                ).fetchall()
                for (raw_p,) in rows:
                    if not isinstance(raw_p, str) or not raw_p.strip():
                        continue
                    try:
                        parsed = json.loads(raw_p)
                    except Exception:
                        continue
                    if not isinstance(parsed, dict):
                        continue
                    if not province_code:
                        pc = parsed.get("province_code") or parsed.get("adcode")
                        if pc is not None and str(pc).strip():
                            province_code = str(pc).strip()
                    if not country_code:
                        cc = parsed.get("country_code")
                        if cc is not None and str(cc).strip():
                            country_code = str(cc).strip().upper()

    if geoms:
        try:
            c = unary_union(geoms).centroid
            if math.isfinite(c.x) and math.isfinite(c.y):
                lon = float(c.x)
                lat = float(c.y)
        except Exception:
            pass

    return lon, lat, province_code, country_code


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
            raw_overrides = ContextBuildingOverrideStore(folder, pid).get_overrides_map()
            overrides_map = expand_context_overrides_map(raw_overrides)
            eff_cond, locked_meta = resolve_effective_planning_conditions(
                folder,
                pid,
                {"is_old_city_renewal": body.is_old_city_renewal},
            )
            eff_old_city = bool(eff_cond.get("is_old_city_renewal", body.is_old_city_renewal))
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
                untagged_context_policy=body.untagged_context_policy,
                is_old_city_renewal=eff_old_city,
                check_offsite_impact=body.check_offsite_impact,
                check_fire_rescue_pad=body.check_fire_rescue_pad,
                context_sensitivity_overrides=overrides_map,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        result["locked_conditions_meta"] = locked_meta

        if body.persist:
            off_raw = result.get("offsite_sunlight")
            pad_raw = result.get("fire_rescue_pad")
            offsite_summary = (
                {
                    "status": off_raw.get("status"),
                    "policy": off_raw.get("policy"),
                    "checked_count": off_raw.get("checked_count"),
                    "impacted_count": off_raw.get("impacted_count"),
                    "blocked_count": off_raw.get("blocked_count"),
                    "unverified_impacted_building_ids": list(off_raw.get("unverified_impacted_building_ids") or []),
                }
                if isinstance(off_raw, dict)
                else None
            )
            pad_summary = (
                {
                    "status": pad_raw.get("status"),
                    "applicable_highrise_count": pad_raw.get("applicable_highrise_count"),
                    "passed_count": pad_raw.get("passed_count"),
                    "blocked_count": pad_raw.get("blocked_count"),
                }
                if isinstance(pad_raw, dict)
                else None
            )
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
                        "old_city_relaxation_applied": bool(result.get("old_city_relaxation_applied", False)),
                        "offsite_sunlight": offsite_summary,
                        "fire_rescue_pad": pad_summary,
                        "locked_conditions_meta": locked_meta,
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
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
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
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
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
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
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
    limit: str | None = Query(None),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            cap = parse_store_limit(limit, default=30)
            items = RuralVillagePlanStore(folder, pid).list_plans(limit=cap)
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        return {
            "project_id": pid,
            "items": items,
            "disclaimer": LEGAL_DISCLAIMER,
        }


# ---------------------------------------------------------------------------
# 5. Global 12-Jurisdiction Regulation Packs & OP1-OP9 Evaluator (L6-A)
# ---------------------------------------------------------------------------


@router.get("/regulations/packs")
def get_global_regulation_packs(project_id: str) -> dict[str, Any]:
    with _project_locked(project_id) as (engine, pid, folder):
        packs = list_global_regulation_packs()
        try:
            profile = LocalRegulationProfileStore(folder, pid).get_profile()
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        lon, lat, pcode, ccode = _read_workspace_site_centroid_and_codes(engine, pid)
        if lon is not None and lat is not None and not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            lon, lat = None, None

        recommended: dict[str, Any] | None = None
        if lon is not None and lat is not None:
            recommended = recommend_global_pack(lon, lat, province_code=pcode, country_code=ccode)
        elif pcode or ccode:
            recommended = recommend_global_pack(116.4, 39.9, province_code=pcode, country_code=ccode)

        recommended_pack_id = (
            str(recommended["pack_id"])
            if isinstance(recommended, dict) and recommended.get("pack_id")
            else (str(profile["pack_id"]) if isinstance(profile, dict) else "cn_east_yangtze")
        )
        active_pack_id = str(profile["pack_id"]) if isinstance(profile, dict) else recommended_pack_id
        custom_overrides = dict(profile.get("custom_overrides") or {}) if isinstance(profile, dict) else {}
        hemisphere = recommended.get("hemisphere") if (isinstance(recommended, dict) and lat is not None) else None

        return {
            "project_id": pid,
            "active_pack_id": active_pack_id,
            "recommended_pack_id": recommended_pack_id,
            "hemisphere": hemisphere,
            "site_latitude_deg": round(lat, 5) if lat is not None else None,
            "packs": packs,
            "custom_overrides": custom_overrides,
        }


@router.post("/regulations/profile")
def post_global_regulation_profile(body: RegulationProfileBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            load_global_regulation_pack(body.pack_id, overrides=body.custom_overrides)
            saved = LocalRegulationProfileStore(folder, pid).save_profile(
                body.pack_id,
                custom_overrides=body.custom_overrides,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        profile_view = {
            "project_id": pid,
            "pack_id": saved["pack_id"],
            "custom_overrides": saved["custom_overrides"],
            "updated_at": saved["updated_at"],
        }
        return {
            "project_id": pid,
            "pack_id": saved["pack_id"],
            "custom_overrides": saved["custom_overrides"],
            "updated_at": saved["updated_at"],
            "profile": profile_view,
            "effective_pack": saved["effective_pack"],
        }


def _load_massing_buildings_for_eval(
    folder,
    pid: str,
    *,
    study_id: str | None = None,
    selected_variant: str = "A",
) -> list[dict[str, Any]]:
    try:
        from desktop.backend.harness_s4.engine import MassingStudyStore

        studies = MassingStudyStore(folder, pid).list_studies(limit=20)
        chosen = next((s for s in studies if s.get("study_id") == study_id), studies[0] if studies else None)
        if not chosen:
            return []
        comp = chosen.get("comparison") or {}
        var = comp.get("variant_b" if selected_variant.upper() == "B" else "variant_a") or {}
        fc = var.get("features") or {}
        out: list[dict[str, Any]] = []
        for feat in fc.get("features") or []:
            props = feat.get("properties") or {}
            if props.get("op") == "massing" and isinstance(feat.get("geometry"), dict):
                out.append({
                    "building_id": str(props.get("feature_ref") or f"bldg_{len(out) + 1}"),
                    "height_m": float(props.get("height_m") or 12.0),
                    "floors": int(props.get("top_floors") or props.get("floors") or 3),
                    "role": "proposed",
                    "geometry": feat["geometry"],
                })
        return out
    except Exception:
        return []


def _load_scene_buildings_for_eval(folder, pid: str, *, scene_id: str | None = None) -> list[dict[str, Any]]:
    try:
        from desktop.backend.harness_modeling.scene_ir import SceneIRStore, scene_ir_to_wgs84_overlay

        store = SceneIRStore(folder, pid)
        scene = store.get_scene(scene_id) if scene_id else None
        if scene is None:
            recent = store.list_scenes(limit=1)
            if recent:
                scene = store.get_scene(str(recent[0]["scene_id"]))
        if not isinstance(scene, dict):
            return []
        fc = scene_ir_to_wgs84_overlay(scene)
        out: list[dict[str, Any]] = []
        for feat in (fc.get("features") or []):
            props = feat.get("properties") or {}
            geom = feat.get("geometry")
            if props.get("layer") == "building" and isinstance(geom, dict):
                out.append({
                    "building_id": str(props.get("building_id") or feat.get("id") or f"scene_bldg_{len(out) + 1}"),
                    "name": str(props.get("name") or ""),
                    "height_m": props.get("height_m"),
                    "floors": props.get("floors"),
                    "role": props.get("role") or "proposed",
                    "geometry": geom,
                })
        return out
    except Exception:
        return []


@router.post("/regulations/evaluate")
def post_evaluate_global_regulations(body: GlobalRegulationEvaluateBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        buildings = list(body.buildings)
        if not buildings:
            if body.study_id or body.source in ("saved_study", "last_massing"):
                buildings = _load_massing_buildings_for_eval(
                    folder,
                    pid,
                    study_id=body.study_id,
                    selected_variant=str(body.selected_variant or "A"),
                )
            elif body.scene_id or body.source == "scene_ir":
                buildings = _load_scene_buildings_for_eval(folder, pid, scene_id=body.scene_id)
            if not buildings:
                buildings = _read_workspace_buildings(engine, pid, role="proposed")

        parcel_boundary = body.parcel_boundary
        if parcel_boundary is None:
            ws_plots = _read_workspace_plots(engine, pid, limit=5)
            if ws_plots and isinstance(ws_plots[0].get("geometry"), dict):
                parcel_boundary = ws_plots[0]["geometry"]
            else:
                parcel_boundary = _read_workspace_boundary_geom(engine, pid)

        geom_items = list(buildings)
        if isinstance(parcel_boundary, dict):
            geom_items.append({"geometry": parcel_boundary})
        bbox = _wgs_bbox_from_items(geom_items, pad_deg=0.002)

        roads = body.roads
        if roads is None:
            ws_roads = _read_workspace_roads(engine, pid, bbox=bbox)
            if ws_roads:
                roads = ws_roads

        water_geoms = body.water_geoms
        if water_geoms is None:
            ws_water = _read_workspace_water(engine, pid, bbox=bbox)
            if ws_water:
                water_geoms = ws_water

        fallback_geoms: list[Any] = [parcel_boundary] if parcel_boundary is not None else []
        for b in buildings[:5]:
            if isinstance(b, dict) and isinstance(b.get("geometry"), dict):
                fallback_geoms.append(b["geometry"])
        lon, lat, pcode, ccode = _read_workspace_site_centroid_and_codes(engine, pid, fallback_geoms=fallback_geoms)

        try:
            profile = LocalRegulationProfileStore(folder, pid).get_profile()
            if body.pack_id:
                resolved_pack_id = body.pack_id
            elif isinstance(profile, dict) and profile.get("pack_id"):
                resolved_pack_id = str(profile["pack_id"])
            elif lon is not None and lat is not None:
                resolved_pack_id = str(recommend_global_pack(lon, lat, province_code=pcode, country_code=ccode)["pack_id"])
            elif pcode or ccode:
                resolved_pack_id = str(
                    recommend_global_pack(116.4, 39.9, province_code=pcode, country_code=ccode)["pack_id"]
                )
            else:
                resolved_pack_id = "cn_east_yangtze"

            merged_overrides: dict[str, Any] = {}
            if isinstance(profile, dict) and profile.get("pack_id") == resolved_pack_id:
                if isinstance(profile.get("custom_overrides"), dict):
                    merged_overrides.update(profile["custom_overrides"])
            if isinstance(body.custom_overrides, dict):
                merged_overrides.update(body.custom_overrides)

            result = evaluate_global_regulations(
                pack_id=resolved_pack_id,
                parcel_boundary=parcel_boundary,
                buildings=buildings,
                roads=roads,
                water_geoms=water_geoms,
                slope_geoms=body.slope_geoms,
                open_spaces=body.open_spaces,
                front_road_width_m=body.front_road_width_m,
                surface_areas_m2=body.surface_areas_m2,
                exempt_gfa_m2=body.exempt_gfa_m2,
                pops_area_m2=body.pops_area_m2,
                arcade_frontage_ratio_pct=body.arcade_frontage_ratio_pct,
                slope_height_m=body.slope_height_m,
                custom_overrides=merged_overrides or None,
                folder=folder,
                project_id=pid,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, FileNotFoundError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        # Ensure summary exposes both canonical (*_count / total_operators) and compact (total/ok/blocked/insufficient_data) keys
        op_results = result.get("operator_results") or []
        summary = dict(result.get("summary") or {})
        not_applicable_count = sum(1 for op in op_results if op.get("applicable") is False)
        summary["not_applicable_count"] = not_applicable_count
        summary["total"] = int(summary.get("total_operators", len(op_results)))
        summary["ok"] = int(summary.get("ok_count", 0))
        summary["blocked"] = int(summary.get("blocked_count", 0))
        summary["insufficient_data"] = int(summary.get("insufficient_data_count", 0))
        result["summary"] = summary

        if body.persist:
            try:
                rec = PlanningReceiptStore(folder, pid).save_receipt(
                    solver_kind="global_regulations",
                    operator_rev=result["operator_rev"],
                    status=result["status"],
                    reason_code=result["reason_code"],
                    analysis_crs=result["analysis_crs"],
                    summary={
                        "pack_id": result["pack_id"],
                        "pack_title_zh": result.get("pack_title_zh"),
                        "jurisdiction_family": result.get("jurisdiction_family"),
                        "total_operators": summary["total"],
                        "ok_count": summary["ok"],
                        "blocked_count": summary["blocked"],
                        "insufficient_data_count": summary["insufficient_data"],
                        "blocked_operators": summary.get("blocked_operators") or [],
                        "locked_conditions_meta": result.get("locked_conditions_meta"),
                    },
                )
                result = {**rec, **result}
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc

            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_global_zoning_envelope",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig

        return result


# ---------------------------------------------------------------------------
# 6. Statutory Planning Conditions Ledger (Human-Only Lock) & Context Overrides
# ---------------------------------------------------------------------------


@router.get("/conditions")
def get_planning_conditions_state(project_id: str) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            state = PlanningConditionsLedgerStore(folder, pid).get_state()
            overrides = ContextBuildingOverrideStore(folder, pid).list_overrides()
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        return {
            "project_id": pid,
            "locked": state["locked"],
            "latest_draft": state["latest_draft"],
            "history_count": state["history_count"],
            "context_overrides": overrides,
        }


@router.post("/conditions/extract")
def post_extract_planning_conditions(body: ConditionsExtractBody) -> dict[str, Any]:
    # Verify active project binding first, then release before pm.access() scan to avoid lock contention.
    with _project_locked(body.project_id) as (engine, pid, _folder):
        bound_engine = engine
        bound_pid = pid

    try:
        extracted = extract_conditions_from_project_materials(
            bound_engine,
            bound_pid,
            material_ids=body.material_ids,
        )
    except LayerConflict:
        raise HTTPException(409, detail="PROJECT_CHANGED") from None
    except StoreError as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc

    draft_rec: dict[str, Any] | None = None
    if body.save_draft and int(extracted.get("matched_field_count") or 0) > 0:
        with _project_locked(body.project_id) as (_engine, pid, folder):
            try:
                draft_rec = PlanningConditionsLedgerStore(folder, pid).save_draft(
                    conditions=extracted["conditions"],
                    provenance=extracted["provenance"],
                    note="本地零外发资料库自动抽取草案（待人工审定）",
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            except ValueError as exc:
                raise HTTPException(422, detail=str(exc)) from exc

    return {
        "project_id": bound_pid,
        "status": extracted["status"],
        "reason_code": extracted["reason_code"],
        "outbound_bytes": 0,
        "scanned_materials": extracted["scanned_materials"],
        "matched_field_count": extracted["matched_field_count"],
        "conditions": extracted["conditions"],
        "provenance": extracted["provenance"],
        "draft": draft_rec,
        "disclaimer": LEGAL_DISCLAIMER,
    }


@router.post("/conditions/lock")
def post_lock_planning_conditions(body: ConditionsLockBody) -> dict[str, Any]:
    """Human UI Action ONLY: lock human-verified planning conditions as immutable hard bounds."""
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            store = PlanningConditionsLedgerStore(folder, pid)
            locked_rec = store.lock_conditions(
                conditions=body.conditions,
                provenance=body.provenance,
                note=body.note,
                locked_by="human_ui",
            )
            state = store.get_state()
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        return {
            "project_id": pid,
            "record": locked_rec,
            "locked": state["locked"],
            "latest_draft": state["latest_draft"],
            "history_count": state["history_count"],
        }


@router.post("/conditions/unlock")
def post_unlock_planning_conditions(body: ConditionsUnlockBody) -> dict[str, Any]:
    """Human UI Action ONLY: unlock active planning conditions while keeping append-only audit trail."""
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            store = PlanningConditionsLedgerStore(folder, pid)
            unlocked_rec = store.unlock_conditions(
                note=body.note,
                locked_by="human_ui",
            )
            state = store.get_state()
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc

        return {
            "project_id": pid,
            "record": unlocked_rec,
            "unlocked": unlocked_rec,
            "locked": None,
            "latest_draft": state["latest_draft"],
            "history_count": state["history_count"],
        }


@router.post("/context-buildings/override")
def post_context_buildings_override(body: ContextBuildingOverridesBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            store = ContextBuildingOverrideStore(folder, pid)
            updated = store.upsert_overrides(
                [item.model_dump() for item in body.overrides],
                verified_by="human_ui",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc

        return {
            "project_id": pid,
            "updated_count": len(body.overrides),
            "context_overrides": updated,
        }


# ---------------------------------------------------------------------------
# 7. Comprehensive Rural Land Consolidation & Natural Hazard Avoidance (L6-B)
# ---------------------------------------------------------------------------


@router.post("/rural-consolidation")
def post_rural_consolidation(body: RuralConsolidationBody) -> dict[str, Any]:
    village_name = body.village_name or "未命名村庄"
    tractor_access_radius_m = 250.0 if body.tractor_access_radius_m is None else body.tractor_access_radius_m
    reclamation_yield_ratio = 0.80 if body.reclamation_yield_ratio is None else body.reclamation_yield_ratio
    village_self_retained_quota_m2 = (
        0.0 if body.village_self_retained_quota_m2 is None else body.village_self_retained_quota_m2
    )
    geohazard_buffer_m = 30.0 if body.geohazard_buffer_m is None else body.geohazard_buffer_m
    water_l_per_capita_day = 120.0 if body.water_l_per_capita_day is None else body.water_l_per_capita_day
    sewage_discharge_coeff = 0.80 if body.sewage_discharge_coeff is None else body.sewage_discharge_coeff
    parking_spaces_per_100_peak_pop = (
        5.0 if body.parking_spaces_per_100_peak_pop is None else body.parking_spaces_per_100_peak_pop
    )

    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            result = solve_rural_consolidation(
                village_name=village_name,
                existing_farmland_patches=body.existing_farmland_patches,
                consolidated_farmland_patches=body.consolidated_farmland_patches,
                agri_roads_or_canals=body.agri_roads_or_canals,
                occupied_farmland_records=body.occupied_farmland_records,
                supplemented_farmland_records=body.supplemented_farmland_records,
                tractor_access_radius_m=tractor_access_radius_m,
                idle_homesteads=body.idle_homesteads,
                reclamation_yield_ratio=reclamation_yield_ratio,
                point_supply_allocations=body.point_supply_allocations,
                village_self_retained_quota_m2=village_self_retained_quota_m2,
                proposed_sites=body.proposed_sites,
                flood_inundation_zones=body.flood_inundation_zones,
                geohazard_zones=body.geohazard_zones,
                geohazard_buffer_m=geohazard_buffer_m,
                steep_slope_gt25_zones=body.steep_slope_gt25_zones,
                permanent_population=body.permanent_population,
                elderly_65_plus_pct=body.elderly_65_plus_pct,
                holiday_peak_population=body.holiday_peak_population,
                distance_to_township_km=body.distance_to_township_km,
                provided_facilities=body.provided_facilities,
                water_l_per_capita_day=water_l_per_capita_day,
                sewage_discharge_coeff=sewage_discharge_coeff,
                parking_spaces_per_100_peak_pop=parking_spaces_per_100_peak_pop,
                analysis_crs=body.analysis_crs,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                saved = RuralConsolidationStore(folder, pid).save_plan(
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                    boundary_revision=body.boundary_revision,
                    project_version=body.project_version,
                    note=body.note,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            result = {
                **result,
                "plan_id": saved["plan_id"],
                "result_digest": saved["result_digest"],
                "created_at": saved["created_at"],
                "receipt_id": saved["plan_id"],
            }
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_rural_consolidation_and_hazards",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                title_override=f"全域土地综合整治 · {village_name}",
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig

        return result
