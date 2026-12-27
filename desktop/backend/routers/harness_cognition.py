"""L6-F Cognition, Multi-Objective Pareto, Disciplinary Joint Review,
Human-Only Design Lock Co-Creation & Golden Planning Eval Benchmark Router
(`/api/v1/harness-cognition`).

Endpoints (14 routes):
 1. POST   /api/v1/harness-cognition/pareto-frontier
 2. POST   /api/v1/harness-cognition/morphology-critic
 3. POST   /api/v1/harness-cognition/joint-review
 4. POST   /api/v1/harness-cognition/design-locks/diff
 5. GET    /api/v1/harness-cognition/design-locks?project_id={pid}&active_only=true&limit=100
 6. POST   /api/v1/harness-cognition/design-locks/confirm  (Human UI ONLY -> 403 on AI/agent)
 7. DELETE /api/v1/harness-cognition/design-locks/{lock_id}?project_id={pid}&actor=human_ui (Human UI ONLY)
 8. POST   /api/v1/harness-cognition/design-locks/rebalance
 9. GET    /api/v1/harness-cognition/preferences?project_id={pid}&limit=100
10. POST   /api/v1/harness-cognition/preferences
11. DELETE /api/v1/harness-cognition/preferences/{pref_key}?project_id={pid}
12. POST   /api/v1/harness-cognition/benchmark/run
13. GET    /api/v1/harness-cognition/benchmark/runs?project_id={pid}&mode?&limit=30
14. GET    /api/v1/harness-cognition/overview?project_id={pid}

Security & Isolation Invariants:
- Protected by `Depends(verify_session_token)` and bound via `_project_locked(project_id)`.
- Strict Pydantic validation (`extra="forbid"`, `allow_inf_nan=False`, `StrictBool`, `StrictInt`, bounds).
- Strictly READ-ONLY on `workspace.duckdb` and `project-materials.duckdb`.
- All GET routes are strictly READ-ONLY (0-byte SHA-256 unchanged on ALL DuckDB files; never creates a
  missing `harness-proposals.duckdb`).
- Exception order strictly preserves `StoreError` BEFORE `LayerConflict` BEFORE `(ValueError, *_GEOM_ERRORS)`.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_cognition import (
    BenchmarkEvalStore,
    HumanDesignLockStore,
    PlannerPreferenceStore,
    execute_disciplinary_joint_review,
    execute_golden_benchmark,
    execute_human_edit_diff,
    execute_pareto_massing_frontier,
    execute_rebalance_around_locks,
    execute_spatial_morphology_critic,
    list_golden_benchmark_cases,
    read_cognition_summary_from_db_ro,
)
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-cognition",
    tags=["harness-cognition"],
    dependencies=[Depends(verify_session_token)],
)

BenchmarkModeLiteral = Literal["deterministic", "live_agent"]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParetoFrontierBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str | None = Field(default=None, min_length=1, max_length=128)
    parcel_geometry: dict[str, Any] | None = None
    planning_conditions: dict[str, Any] | None = None
    human_design_locks: list[dict[str, Any]] | None = None
    protected_locks: list[dict[str, Any]] | dict[str, Any] | None = None
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None
    proforma_assumptions: dict[str, Any] | None = None
    max_evals: StrictInt = Field(default=48, ge=12, le=96)
    seed: StrictInt = Field(default=42, ge=0, le=1_000_000)
    study_id: str | None = Field(default=None, min_length=1, max_length=128)
    analysis_crs: str | None = Field(default="auto", max_length=64)
    persist: StrictBool = True


class MorphologyCriticBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    parcel_ref: str | None = Field(default=None, min_length=1, max_length=128)
    parcel_boundary: dict[str, Any] | None = None
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None
    btz_setback_m: float = Field(default=6.0, gt=0.0, le=100.0, allow_inf_nan=False)
    analysis_crs: str | None = Field(default="auto", max_length=64)


class JointReviewBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str | None = Field(default=None, min_length=1, max_length=128)
    parcel_geometry: dict[str, Any] | None = None
    buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    context_buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    abutting_roads: list[dict[str, Any]] | dict[str, Any] | None = None
    planning_conditions: dict[str, Any] | None = None
    underground_params: dict[str, Any] | None = None
    wind_params: dict[str, Any] | None = None
    proforma_params: dict[str, Any] | None = None
    ownership_parcels: list[dict[str, Any]] | None = None
    e2sfca_params: dict[str, Any] | None = None
    precomputed_receipts: dict[str, Any] | None = None
    board_id: str | None = Field(default=None, min_length=1, max_length=128)
    analysis_crs: str | None = Field(default="auto", max_length=64)
    persist: StrictBool = True


class DesignLockDiffBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    baseline_buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    edited_buildings: list[dict[str, Any]] | dict[str, Any] | None = None
    imported_dxf_audit: dict[str, Any] | None = None
    sp1_anchors: list[dict[str, Any]] | None = None
    diff_id: str | None = Field(default=None, min_length=1, max_length=128)
    move_threshold_m: float = Field(default=0.5, gt=0.0, le=50.0, allow_inf_nan=False)
    height_threshold_m: float = Field(default=0.3, gt=0.0, le=20.0, allow_inf_nan=False)
    iou_match_min: float = Field(default=0.15, gt=0.0, lt=1.0, allow_inf_nan=False)
    analysis_crs: str | None = Field(default="auto", max_length=64)


class ConfirmDesignLocksBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    locks: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    source_diff_id: str | None = Field(default=None, min_length=1, max_length=128)
    confirmed_by: str = Field(default="human_ui", min_length=1, max_length=64)


class RebalanceDesignLocksBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str | None = Field(default=None, min_length=1, max_length=128)
    parcel_geometry: dict[str, Any] | None = None
    active_locks: list[dict[str, Any]] | None = None
    planning_conditions: dict[str, Any] | None = None
    target_far: float | None = Field(default=None, gt=0.0, le=25.0, allow_inf_nan=False)
    floor_height_m: float = Field(default=3.2, gt=1.5, le=12.0, allow_inf_nan=False)
    setback_m: float = Field(default=5.0, ge=0.0, le=100.0, allow_inf_nan=False)
    analysis_crs: str | None = Field(default="auto", max_length=64)


class SetPreferenceBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    pref_key: str = Field(min_length=1, max_length=128)
    pref_value: Any = Field(...)
    origin: str = Field(default="human_ui", min_length=1, max_length=64)


class BenchmarkRunBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    case_ids: list[str] | None = Field(default=None, min_length=1, max_length=18)
    suites: list[str] | None = Field(default=None, min_length=1, max_length=3)
    mode: BenchmarkModeLiteral = "deterministic"
    model_name: str | None = Field(default=None, min_length=1, max_length=128)
    max_budget_cny: float = Field(default=0.0, ge=0.0, le=500.0, allow_inf_nan=False)
    max_turns: StrictInt = Field(default=8, ge=1, le=32)
    seed: StrictInt = Field(default=42, ge=0, le=1_000_000)
    run_id: str | None = Field(default=None, min_length=1, max_length=128)
    persist: StrictBool = True


def _parse_query_limit(raw: str | None, *, default: int) -> int:
    """Strictly validate query `limit` in [1, 200], raising HTTP 400 `INVALID_LIMIT`
    for non-ASCII digits, non-integers, oversized (>18 digits), `<= 0`, or `> 200`.
    """
    if raw is None:
        return default
    s = raw.strip()
    if not s or len(s) > 18 or not (s.isascii() and s.isdigit()):
        raise StoreError("INVALID_LIMIT", status_code=400)
    iv = int(s)
    if iv <= 0 or iv > 200:
        raise StoreError("INVALID_LIMIT", status_code=400)
    return iv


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


# ---------------------------------------------------------------------------
# 1. 5-Objective Pareto Massing Frontier
# ---------------------------------------------------------------------------


@router.post("/pareto-frontier")
def post_pareto_frontier(body: ParetoFrontierBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_pareto_massing_frontier(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                parcel_ref=body.parcel_ref,
                parcel_geometry=body.parcel_geometry,
                planning_conditions=body.planning_conditions,
                human_design_locks=body.human_design_locks,
                protected_locks=body.protected_locks,
                context_buildings=body.context_buildings,
                abutting_roads=body.abutting_roads,
                proforma_assumptions=body.proforma_assumptions,
                max_evals=body.max_evals,
                seed=body.seed,
                study_id=body.study_id,
                analysis_crs=body.analysis_crs,
                persist=body.persist,
                record_figure=body.persist,
                origin="human",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 2. Independent Spatial Morphology Critic
# ---------------------------------------------------------------------------


@router.post("/morphology-critic")
def post_morphology_critic(body: MorphologyCriticBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_spatial_morphology_critic(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                buildings=body.buildings,
                parcel_ref=body.parcel_ref,
                parcel_boundary=body.parcel_boundary,
                abutting_roads=body.abutting_roads,
                btz_setback_m=body.btz_setback_m,
                analysis_crs=body.analysis_crs,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 3. 4-Discipline Planning Institute Joint Review Board
# ---------------------------------------------------------------------------


@router.post("/joint-review")
def post_joint_review(body: JointReviewBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_disciplinary_joint_review(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                parcel_ref=body.parcel_ref,
                parcel_geometry=body.parcel_geometry,
                buildings=body.buildings,
                context_buildings=body.context_buildings,
                abutting_roads=body.abutting_roads,
                planning_conditions=body.planning_conditions,
                underground_params=body.underground_params,
                wind_params=body.wind_params,
                proforma_params=body.proforma_params,
                ownership_parcels=body.ownership_parcels,
                e2sfca_params=body.e2sfca_params,
                precomputed_receipts=body.precomputed_receipts,
                board_id=body.board_id,
                analysis_crs=body.analysis_crs,
                persist=body.persist,
                record_figure=body.persist,
                origin="human",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 4–8. Bidirectional Human-Edit Diff, Human-Only Design Locks & Rebalance
# ---------------------------------------------------------------------------


@router.post("/design-locks/diff")
def post_design_locks_diff(body: DesignLockDiffBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_human_edit_diff(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                baseline_buildings=body.baseline_buildings,
                edited_buildings=body.edited_buildings,
                imported_dxf_audit=body.imported_dxf_audit,
                sp1_anchors=body.sp1_anchors,
                diff_id=body.diff_id,
                move_threshold_m=body.move_threshold_m,
                height_threshold_m=body.height_threshold_m,
                iou_match_min=body.iou_match_min,
                analysis_crs=body.analysis_crs,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.get("/design-locks")
def get_design_locks(
    project_id: str = Query(..., min_length=1, max_length=96),
    active_only: bool = Query(True),
    limit: str | None = Query(None),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            cap = _parse_query_limit(limit, default=100)
            items = HumanDesignLockStore(folder, pid).list_locks(
                active_only=active_only,
                limit=cap,
            )
            return {
                "status": "ok",
                "project_id": pid,
                "active_only": active_only,
                "count": len(items),
                "items": items,
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.post("/design-locks/confirm")
def post_confirm_design_locks(body: ConfirmDesignLocksBody) -> dict[str, Any]:
    """Human UI ONLY confirmation endpoint (`confirmed_by != 'human_ui'` -> HTTP 403)."""
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            store = HumanDesignLockStore(folder, pid)
            items = store.confirm_locks(
                locks=body.locks,
                confirmed_by=body.confirmed_by,
                source_diff_id=body.source_diff_id,
            )
            active_locks = store.list_locks(active_only=True, limit=100)
            return {
                "status": "ok",
                "project_id": pid,
                "confirmed_count": len(items),
                "items": items,
                "active_locks": active_locks,
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.delete("/design-locks/{lock_id}")
def delete_design_lock(
    lock_id: str,
    project_id: str = Query(..., min_length=1, max_length=96),
    actor: str = Query("human_ui", min_length=1, max_length=64),
) -> dict[str, Any]:
    """Human UI ONLY deactivation endpoint (`actor != 'human_ui'` -> HTTP 403, missing -> HTTP 404)."""
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            rec = HumanDesignLockStore(folder, pid).deactivate_lock(lock_id, actor=actor)
            return {
                "status": "ok",
                "project_id": pid,
                "lock_id": lock_id,
                "deactivated": True,
                "record": rec,
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.post("/design-locks/rebalance")
def post_rebalance_design_locks(body: RebalanceDesignLocksBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        try:
            return execute_rebalance_around_locks(
                project_dir=folder,
                project_id=pid,
                engine=engine,
                parcel_ref=body.parcel_ref,
                parcel_geometry=body.parcel_geometry,
                active_locks=body.active_locks,
                planning_conditions=body.planning_conditions,
                target_far=body.target_far,
                floor_height_m=body.floor_height_m,
                setback_m=body.setback_m,
                analysis_crs=body.analysis_crs,
                record_figure=False,
                origin="human",
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 9. Planner Preference Memory (Read / Set / Delete)
# ---------------------------------------------------------------------------


@router.get("/preferences")
def get_preferences(
    project_id: str = Query(..., min_length=1, max_length=96),
    limit: str | None = Query(None),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            cap = _parse_query_limit(limit, default=100)
            items = PlannerPreferenceStore(folder, pid).list_preferences(limit=cap)
            return {
                "status": "ok",
                "project_id": pid,
                "count": len(items),
                "items": items,
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.post("/preferences")
def post_preference(body: SetPreferenceBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            rec = PlannerPreferenceStore(folder, pid).set_preference(
                pref_key=body.pref_key,
                pref_value=body.pref_value,
                origin=body.origin,
            )
            return {
                "status": "ok",
                "project_id": pid,
                "preference": rec,
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.delete("/preferences/{pref_key}")
def delete_preference(
    pref_key: str,
    project_id: str = Query(..., min_length=1, max_length=96),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            res = PlannerPreferenceStore(folder, pid).delete_preference(pref_key)
            return {
                "status": "ok",
                **res,
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 10–11. 18-Case Global Golden Planning Eval Benchmark
# ---------------------------------------------------------------------------


@router.post("/benchmark/run")
def post_benchmark_run(body: BenchmarkRunBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            return execute_golden_benchmark(
                project_dir=folder,
                project_id=pid,
                case_ids=body.case_ids,
                suites=body.suites,
                mode=body.mode,
                model_name=body.model_name,
                max_budget_cny=body.max_budget_cny,
                max_turns=body.max_turns,
                seed=body.seed,
                run_id=body.run_id,
                persist=body.persist,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


@router.get("/benchmark/runs")
def get_benchmark_runs(
    project_id: str = Query(..., min_length=1, max_length=96),
    mode: BenchmarkModeLiteral | None = Query(None),
    limit: str | None = Query(None),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            cap = _parse_query_limit(limit, default=30)
            items = BenchmarkEvalStore(folder, pid).list_runs(mode=mode, limit=cap)
            return {
                "status": "ok",
                "project_id": pid,
                "count": len(items),
                "items": items,
                "available_cases": list_golden_benchmark_cases(),
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 12. Strictly Read-Only Overview Aggregate
# ---------------------------------------------------------------------------


@router.get("/overview")
def get_cognition_overview(
    project_id: str = Query(..., min_length=1, max_length=96),
) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        try:
            summary = read_cognition_summary_from_db_ro(folder, pid)
            return {
                "status": "ok",
                "project_id": pid,
                "latest_pareto": summary["latest_pareto"],
                "latest_joint_review": summary["latest_joint_review"],
                "active_design_locks": summary["active_design_locks"],
                "preferences": summary["preferences"],
                "latest_benchmark": summary["latest_benchmark"],
                "available_cases": list_golden_benchmark_cases(),
            }
        except StoreError as exc:
            raise HTTPException(exc.status_code, detail=exc.code) from exc
        except LayerConflict as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except (ValueError, *_GEOM_ERRORS) as exc:
            raise HTTPException(422, detail=str(exc)) from exc
