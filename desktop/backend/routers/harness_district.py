"""L6-B District Capacity Transfer, Semantic Subdivision, Ownership & Renewal Pro Forma Router (`/api/v1/harness-district`).

Endpoints:
- POST /api/v1/harness-district/capacity-transfer
- POST /api/v1/harness-district/network-subdivision
- GET  /api/v1/harness-district/ownership              (strictly read-only, 0-byte unchanged DB)
- POST /api/v1/harness-district/ownership              (Human UI audited upsert ONLY)
- POST /api/v1/harness-district/renewal-proforma

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `active_project(project_id)`.
- Strictly READ-ONLY on `workspace.duckdb` and `project-materials.duckdb`.
- All L6-B drafts, ownership records & financial models persist exclusively inside
  `<project_dir>/harness-proposals.duckdb` using `_DB_LOCK` and `_DB_CONFIG`.
- `except StoreError` ALWAYS precedes `except ValueError` so StoreError HTTP status codes are preserved.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_district import (
    CAPACITY_TRANSFER_REV,
    DistrictCapacityTransferStore,
    NetworkSubdivisionStore,
    ParcelOwnershipStore,
    RenewalProFormaStore,
    analyze_ownership_fragmentation,
    solve_district_capacity_transfer,
    solve_renewal_proforma,
)
from desktop.backend.harness_district.tool_pack import dispatch_network_subdivision_op
from desktop.backend.harness_figures import maybe_record_tool_figure
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-district",
    tags=["harness-district"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CapacityTransferBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    unit_total_gfa_cap_m2: float = Field(gt=0.0, le=1_000_000_000.0, allow_inf_nan=False)
    parcels: list[dict[str, Any]] = Field(default_factory=list, max_length=300)
    population_per_100m2_res: float | None = Field(default=None, gt=0.0, le=50.0, allow_inf_nan=False)
    district_road_capacity_pcu_hr: float | None = Field(default=None, gt=0.0, le=1_000_000.0, allow_inf_nan=False)
    supplied_facilities_m2: dict[str, float] | None = None
    transfer_policy: Literal["tod_priority", "proportional_headroom", "min_height_impact"] = "tod_priority"
    auto_mode_share: float = Field(default=0.30, ge=0.05, le=0.95, allow_inf_nan=False)
    avg_occupancy: float = Field(default=1.30, ge=1.0, le=4.0, allow_inf_nan=False)
    title: str | None = Field(default=None, max_length=120)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class NetworkSubdivisionBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    op: Literal["connect_dead_end", "widen_road", "sight_chamfer", "split_by_ratio", "merge"]
    target_road_ref: str | None = Field(default=None, max_length=128)
    connect_to_road_ref: str | None = Field(default=None, max_length=128)
    new_width_m: float = Field(default=12.0, gt=0.0, le=120.0, allow_inf_nan=False)
    existing_width_m: float | None = Field(default=None, gt=0.0, le=200.0, allow_inf_nan=False)
    proposed_width_m: float | None = Field(default=None, gt=0.0, le=300.0, allow_inf_nan=False)
    min_buildable_area_m2: float = Field(default=400.0, ge=0.0, le=10_000_000.0, allow_inf_nan=False)
    chamfer_m: float = Field(default=5.0, gt=0.0, le=50.0, allow_inf_nan=False)
    proximity_tolerance_m: float = Field(default=25.0, gt=0.0, le=200.0, allow_inf_nan=False)
    parcel_refs: list[str] | None = Field(default=None, max_length=200)
    split_axis: Literal["major", "along_major_axis", "minor", "along_minor_axis", "by_road_ref"] = "minor"
    split_ratios: list[float] | None = Field(default=None, max_length=50)
    split_line_road_ref: str | None = Field(default=None, max_length=128)
    internal_road_width_m: float = Field(default=0.0, ge=0.0, le=100.0, allow_inf_nan=False)
    roads: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    parcels: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    protected_locks: list[dict[str, Any]] | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=120)
    analysis_crs: str | None = Field(default=None, max_length=32)
    persist: StrictBool = True


class OwnershipRecordItemBody(StrictBody):
    parcel_id: str = Field(min_length=1, max_length=96)
    ownership_class: Literal[
        "state_owned_allocated",
        "state_owned_granted",
        "collective_construction",
        "private_residential_strata",
        "public_institution",
        "mixed_unknown",
    ]
    area_m2: float = Field(gt=0.0, allow_inf_nan=False)
    household_count: int = Field(default=0, ge=0)
    owner_count: int | None = Field(default=None, ge=0)
    consent_rate_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    existing_gfa_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    source_ref: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=500)


class OwnershipUpsertBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    records: list[OwnershipRecordItemBody] = Field(min_length=1, max_length=500)
    renewal_mode: Literal["organic_mixed", "micro_renewal", "partial_demolition", "full_demolition"] = "organic_mixed"
    consent_threshold_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)


class RenewalProFormaBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    site_area_m2: float | None = Field(default=None, gt=0.0, allow_inf_nan=False)
    demolish_gfa_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    retain_renovate_gfa_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    new_build_gfa_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    resettlement_return_gfa_m2: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    public_handover_gfa_m2: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    self_held_operating_gfa_m2: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    underground_gfa_m2: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    relocation_cost_per_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    renovation_cost_per_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    new_build_cost_per_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    underground_cost_per_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    sale_price_per_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    annual_rent_per_m2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    discount_rate_pct: float | None = Field(default=None, ge=0.0, le=100.0, allow_inf_nan=False)
    horizon_years: int | None = Field(default=None, ge=1, le=50)
    min_target_irr_pct: float | None = Field(default=None, ge=-50.0, le=200.0, allow_inf_nan=False)
    government_subsidy_cny: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    locked_max_far: float | None = Field(default=None, gt=0.0, le=30.0, allow_inf_nan=False)
    debt_ratio_pct: float = Field(default=0.0, ge=0.0, le=100.0, allow_inf_nan=False)
    debt_interest_rate_pct: float = Field(default=0.0, ge=0.0, le=50.0, allow_inf_nan=False)
    transition_rent_per_m2_yr: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    transition_years: float = Field(default=0.0, ge=0.0, le=20.0, allow_inf_nan=False)
    infra_share_cny: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    land_premium_cny: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    occupancy_curve: list[float] | None = Field(default=None, max_length=55)
    opex_ratio_pct: float = Field(default=0.0, ge=0.0, le=100.0, allow_inf_nan=False)
    cap_rate_pct: float | None = Field(default=None, gt=0.0, le=100.0, allow_inf_nan=False)
    phasing_weights: list[float] | None = Field(default=None, max_length=55)
    absorption_weights: list[float] | None = Field(default=None, max_length=55)
    title: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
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


def _read_workspace_plots_for_capacity(engine, pid: str, *, limit: int = 200) -> tuple[list[dict[str, Any]], bool]:
    """Strictly read-only query of `main.plots` + `plot_massing_schemes` for capacity transfer."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    missing_far = False
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "plots"):
            return [], False
        pcols = _table_columns(db, "plots")
        if "geom" not in pcols or "plot_id" not in pcols:
            return [], False

        schemes: dict[str, dict[str, Any]] = {}
        if _table_exists(db, "plot_massing_schemes"):
            scols = _table_columns(db, "plot_massing_schemes")
            if "plot_id" in scols:
                lu_c = "landuse_code" if "landuse_code" in scols else "NULL"
                far_c = "target_far" if "target_far" in scols else "NULL"
                h_c = "height_limit_m" if "height_limit_m" in scols else ("height_m" if "height_m" in scols else "NULL")
                for sr in db.execute(
                    f"SELECT plot_id, {lu_c}, {far_c}, {h_c} FROM main.plot_massing_schemes"
                ).fetchall():
                    schemes[str(sr[0])] = {
                        "landuse_code": sr[1],
                        "far": sr[2],
                        "max_height_m": sr[3],
                    }

        rows = db.execute(
            "SELECT plot_id, ST_AsGeoJSON(geom) FROM main.plots "
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) ORDER BY plot_id LIMIT ?",
            [int(limit)],
        ).fetchall()
        for plot_id, raw_gj in rows:
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            sch = schemes.get(str(plot_id)) or {}
            raw_far = sch.get("far")
            if raw_far is None or isinstance(raw_far, bool):
                missing_far = True
                continue
            try:
                far_val = float(raw_far)
            except (TypeError, ValueError):
                missing_far = True
                continue
            rec: dict[str, Any] = {
                "parcel_id": f"plot_{plot_id}",
                "geometry": gj,
                "landuse_code": str(sch.get("landuse_code") or ""),
                "base_far": far_val,
                "max_far": far_val,
                "role": "fixed",
            }
            if isinstance(sch.get("max_height_m"), (int, float)) and float(sch["max_height_m"]) > 0:
                rec["max_height_m"] = float(sch["max_height_m"])
            out.append(rec)

    return out, (missing_far and not out)


def _read_workspace_plots_named(engine, pid: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.plots` for semantic parcel subdivision/merge."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "plots"):
            return out
        pcols = _table_columns(db, "plots")
        if "geom" not in pcols or "plot_id" not in pcols:
            return out
        rows = db.execute(
            "SELECT plot_id, ST_AsGeoJSON(geom) FROM main.plots "
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) ORDER BY plot_id LIMIT ?",
            [int(limit)],
        ).fetchall()
        for plot_id, raw_gj in rows:
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            out.append({"parcel_id": f"plot_{plot_id}", "geometry": gj})
    return out


def _read_workspace_roads_named(engine, pid: str, *, limit: int = 300) -> list[dict[str, Any]]:
    """Strictly read-only query of `main.roads` with semantic `road_ref`."""
    conn = engine._get_connection(pid)
    out: list[dict[str, Any]] = []
    with closing(conn.cursor()) as db:
        if not _table_exists(db, "roads"):
            return out
        rcols = _table_columns(db, "roads")
        if "geom" not in rcols:
            return out
        id_c = "road_id" if "road_id" in rcols else "rowid"
        rows = db.execute(
            f"SELECT {id_c}, ST_AsGeoJSON(geom) FROM main.roads "
            "WHERE geom IS NOT NULL AND ST_IsValid(geom) LIMIT ?",
            [int(limit)],
        ).fetchall()
        for rid, raw_gj in rows:
            if not raw_gj:
                continue
            try:
                gj = json.loads(raw_gj)
            except Exception:
                continue
            out.append({"road_ref": f"road_{rid}", "geometry": gj})
    return out


# ---------------------------------------------------------------------------
# 1. Multi-Parcel Capacity Transfer
# ---------------------------------------------------------------------------


@router.post("/capacity-transfer")
def post_capacity_transfer(body: CapacityTransferBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        parcels = list(body.parcels)
        if not parcels:
            ws_parcels, missing_far = _read_workspace_plots_for_capacity(engine, pid)
            if missing_far:
                return {
                    "operator_rev": CAPACITY_TRANSFER_REV,
                    "status": "insufficient_data",
                    "reason_code": "MISSING_PARCEL_BASE_FAR",
                    "missing_inputs": ["parcels.base_far"],
                    "message": "工作空间地块尚未配置基准容积率（plot_massing_schemes.target_far），请补充基准容积率参数。",
                }
            parcels = ws_parcels

        try:
            result = solve_district_capacity_transfer(
                parcels,
                body.unit_total_gfa_cap_m2,
                population_per_100m2_res=body.population_per_100m2_res,
                district_road_capacity_pcu_hr=body.district_road_capacity_pcu_hr,
                supplied_facilities_m2=body.supplied_facilities_m2,
                transfer_policy=body.transfer_policy,
                project_dir=folder,
                project_id=pid,
                auto_mode_share=body.auto_mode_share,
                avg_occupancy=body.avg_occupancy,
                analysis_crs=body.analysis_crs or "auto",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                saved = DistrictCapacityTransferStore(folder, pid).save_transfer(
                    title=body.title or f"容量转移_{body.transfer_policy}",
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            result = {
                **result,
                "transfer_id": saved["transfer_id"],
                "title": saved["title"],
                "created_at": saved["created_at"],
                "receipt_id": saved["transfer_id"],
            }
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="solve_district_capacity_transfer",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig

        return result


# ---------------------------------------------------------------------------
# 2. Semantic Road-Network Topology & Parcel Subdivision / Merge
# ---------------------------------------------------------------------------


@router.post("/network-subdivision")
def post_network_subdivision(body: NetworkSubdivisionBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        roads = list(body.roads) if body.roads else _read_workspace_roads_named(engine, pid)
        parcels = list(body.parcels) if body.parcels else _read_workspace_plots_named(engine, pid)

        try:
            result = dispatch_network_subdivision_op(
                op=body.op,
                roads=roads,
                parcels=parcels,
                target_road_ref=body.target_road_ref,
                connect_to_road_ref=body.connect_to_road_ref,
                new_width_m=body.new_width_m,
                existing_width_m=body.existing_width_m,
                proposed_width_m=body.proposed_width_m,
                min_buildable_area_m2=body.min_buildable_area_m2,
                chamfer_m=body.chamfer_m,
                proximity_tolerance_m=body.proximity_tolerance_m,
                parcel_refs=body.parcel_refs,
                split_axis=body.split_axis,
                split_ratios=body.split_ratios,
                split_line_road_ref=body.split_line_road_ref,
                internal_road_width_m=body.internal_road_width_m,
                protected_locks=body.protected_locks,
                analysis_crs=body.analysis_crs or "auto",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                saved = NetworkSubdivisionStore(folder, pid).save_draft(
                    op_kind=body.op,
                    title=body.title or f"路网宗地重构_{body.op}",
                    request_payload=body.model_dump(mode="json"),
                    result=result,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            result = {
                **result,
                "draft_id": saved["draft_id"],
                "op_kind": saved["op_kind"],
                "title": saved["title"],
                "created_at": saved["created_at"],
                "receipt_id": saved["draft_id"],
            }
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="preview_network_and_parcel_subdivision",
                raw_result=result,
                overlay_geojson=result.get("overlay_geojson"),
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig

        return result


# ---------------------------------------------------------------------------
# 3. Property Ownership Registry (GET strictly RO; POST Human UI audited upsert)
# ---------------------------------------------------------------------------


@router.get("/ownership")
def get_ownership_fragmentation(
    project_id: str,
    renewal_mode: Literal["organic_mixed", "micro_renewal", "partial_demolition", "full_demolition"] = "organic_mixed",
    consent_threshold_pct: float | None = Query(default=None, ge=0.0, le=100.0),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            records = ParcelOwnershipStore(folder, pid).list_records()
            fragmentation = analyze_ownership_fragmentation(
                records,
                renewal_mode=renewal_mode,
                consent_threshold_pct=consent_threshold_pct,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        return {
            "project_id": pid,
            "records": records,
            "fragmentation": fragmentation,
        }


@router.post("/ownership")
def post_ownership_upsert(body: OwnershipUpsertBody) -> dict[str, Any]:
    """Human UI Action ONLY: upsert human-audited parcel ownership records."""
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            store = ParcelOwnershipStore(folder, pid)
            all_records = store.upsert_records(
                [item.model_dump() for item in body.records],
                verified_by="human_ui",
            )
            fragmentation = analyze_ownership_fragmentation(
                all_records,
                renewal_mode=body.renewal_mode,
                consent_threshold_pct=body.consent_threshold_pct,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        return {
            "project_id": pid,
            "saved_count": len(body.records),
            "records": all_records,
            "fragmentation": fragmentation,
        }


# ---------------------------------------------------------------------------
# 4. Urban Renewal Full-Cycle Financial Pro Forma
# ---------------------------------------------------------------------------


@router.post("/renewal-proforma")
def post_renewal_proforma(body: RenewalProFormaBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            result = solve_renewal_proforma(
                site_area_m2=body.site_area_m2,
                demolish_gfa_m2=body.demolish_gfa_m2,
                retain_renovate_gfa_m2=body.retain_renovate_gfa_m2,
                new_build_gfa_m2=body.new_build_gfa_m2,
                resettlement_return_gfa_m2=body.resettlement_return_gfa_m2,
                public_handover_gfa_m2=body.public_handover_gfa_m2,
                self_held_operating_gfa_m2=body.self_held_operating_gfa_m2,
                underground_gfa_m2=body.underground_gfa_m2,
                relocation_cost_per_m2=body.relocation_cost_per_m2,
                renovation_cost_per_m2=body.renovation_cost_per_m2,
                new_build_cost_per_m2=body.new_build_cost_per_m2,
                underground_cost_per_m2=body.underground_cost_per_m2,
                sale_price_per_m2=body.sale_price_per_m2,
                annual_rent_per_m2=body.annual_rent_per_m2,
                discount_rate_pct=body.discount_rate_pct,
                horizon_years=body.horizon_years,
                min_target_irr_pct=body.min_target_irr_pct,
                government_subsidy_cny=body.government_subsidy_cny,
                locked_max_far=body.locked_max_far,
                debt_ratio_pct=body.debt_ratio_pct,
                debt_interest_rate_pct=body.debt_interest_rate_pct,
                transition_rent_per_m2_yr=body.transition_rent_per_m2_yr,
                transition_years=body.transition_years,
                infra_share_cny=body.infra_share_cny,
                land_premium_cny=body.land_premium_cny,
                occupancy_curve=body.occupancy_curve,
                opex_ratio_pct=body.opex_ratio_pct,
                cap_rate_pct=body.cap_rate_pct,
                phasing_weights=body.phasing_weights,
                absorption_weights=body.absorption_weights,
                project_dir=folder,
                project_id=pid,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        if body.persist:
            try:
                saved = RenewalProFormaStore(folder, pid).save_model(
                    title=body.title or "城市更新全周期财务测算",
                    inputs=body.model_dump(mode="json"),
                    result=result,
                    created_by="human_ui",
                    note=body.note,
                )
            except StoreError as exc:
                raise HTTPException(exc.status_code, detail=exc.code) from exc
            result = {
                **result,
                "model_id": saved["model_id"],
                "title": saved["title"],
                "model_digest": saved["model_digest"],
                "created_at": saved["created_at"],
                "receipt_id": saved["model_id"],
            }
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_renewal_financial_proforma",
                raw_result=result,
                receipt_id=result.get("receipt_id"),
                origin="human",
            )
            if fig is not None:
                result["figure"] = fig

        return result
