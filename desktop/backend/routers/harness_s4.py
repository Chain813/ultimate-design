"""SP3 Harness router: S4 parametric massing study, regulatory verification, bounded repair & white-model preview."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.harness_s4.engine import (
    MAX_REPAIR_ROUNDS,
    MassingStudyStore,
    build_default_massing_variants,
    evaluate_massing_comparison,
    list_massing_parcels,
    propose_massing_params_with_deepseek,
    render_massing_white_model,
)
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-s4",
    tags=["harness-s4"],
    dependencies=[Depends(verify_session_token)],
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MassingEvaluateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str = Field(min_length=1, max_length=128)
    conditions: dict[str, Any] = Field(default_factory=dict)
    variant_a: dict[str, Any] | None = None
    variant_b: dict[str, Any] | None = None
    auto_repair: StrictBool = False
    max_repair_rounds: int = Field(default=MAX_REPAIR_ROUNDS, ge=0, le=MAX_REPAIR_ROUNDS)
    origin: Literal["human", "ai", "ai_edited"] = "human"


class MassingAiProposeBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str = Field(min_length=1, max_length=128)
    conditions: dict[str, Any] = Field(default_factory=dict)
    design_goal: str = Field(default="", max_length=160)
    auto_repair: StrictBool = True
    max_repair_rounds: int = Field(default=MAX_REPAIR_ROUNDS, ge=0, le=MAX_REPAIR_ROUNDS)
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False


class MassingWhiteModelBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str = Field(min_length=1, max_length=128)
    massing_fc: dict[str, Any]
    mode: Literal["white_model", "plan_white", "canny"] = "white_model"
    view_preset: str = Field(default="birdseye_sw", min_length=2, max_length=40)
    width: int = Field(default=800, ge=320, le=1280)
    height: int = Field(default=560, ge=240, le=960)


class MassingSaveBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    parcel_ref: str = Field(min_length=1, max_length=128)
    parcel_name: str = Field(min_length=1, max_length=120)
    origin: Literal["human", "ai", "ai_edited"] = "human"
    selected_variant: Literal["A", "B"] = "A"
    title: str | None = Field(default=None, max_length=120)
    boundary_revision: str | None = None
    project_version: int | None = Field(default=None, ge=0)
    conditions: dict[str, Any]
    comparison: dict[str, Any]
    register_tree: StrictBool = True


@contextmanager
def _project_locked(project_id: str):
    engine, pid, folder = active_project(project_id)
    try:
        with engine._get_project_lock(pid), engine._lock:
            _active_dir(engine, pid)
            engine._get_connection(pid)
            yield engine, folder
    except (LayerConflict, OSError, ValueError, KeyError):
        raise HTTPException(409, "工程已切换，请刷新页面后重试。") from None


def _project_folder(project_id: str):
    engine, pid, folder = active_project(project_id)
    engine._get_connection(pid)
    return engine, folder


def _resolve_parcel(engine, project_id: str, folder, parcel_ref: str):
    catalog = list_massing_parcels(engine, project_id, folder)
    parcel = next((p for p in catalog["parcels"] if p["parcel_ref"] == parcel_ref), None)
    if parcel is None:
        raise HTTPException(404, f"未找到指定地块：{parcel_ref}")
    return parcel, catalog["protected_locks"]


@router.get("/parcels")
def get_massing_parcels(project_id: str) -> dict[str, Any]:
    with _project_locked(project_id) as (engine, folder):
        return list_massing_parcels(engine, project_id, folder)


@router.post("/evaluate")
def post_evaluate_massing(body: MassingEvaluateBody) -> dict[str, Any]:
    # Note: evaluate_massing_comparison calls evaluate_rules_and_rag which calls pm.access() internally
    # (acquiring project lock). So resolve parcel under _project_folder without outer re-entrant lock.
    engine, folder = _project_folder(body.project_id)
    parcel, protected = _resolve_parcel(engine, body.project_id, folder, body.parcel_ref)
    defaults = build_default_massing_variants(body.conditions)
    va = body.variant_a or defaults["variant_a"]
    vb = body.variant_b or defaults["variant_b"]
    try:
        return evaluate_massing_comparison(
            engine,
            body.project_id,
            parcel["geometry"],
            parcel["parcel_ref"],
            parcel["name"],
            body.conditions,
            va,
            vb,
            origin=body.origin,
            protected_geoms=protected,
            auto_repair=body.auto_repair,
            max_repair_rounds=body.max_repair_rounds,
        )
    except (ContractError, StoreError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/propose-ai")
def post_propose_massing_ai(body: MassingAiProposeBody) -> dict[str, Any]:
    engine, folder = _project_folder(body.project_id)
    parcel, protected = _resolve_parcel(engine, body.project_id, folder, body.parcel_ref)
    try:
        proposal = propose_massing_params_with_deepseek(
            parcel["geometry"],
            body.conditions,
            design_goal=body.design_goal,
            has_protected_locks=bool(protected),
            opt_in=body.allow_remote_summary,
            public_data=body.public_data_confirmed,
        )
        comparison = evaluate_massing_comparison(
            engine,
            body.project_id,
            parcel["geometry"],
            parcel["parcel_ref"],
            parcel["name"],
            body.conditions,
            proposal["variant_a_params"],
            proposal["variant_b_params"],
            origin="ai",
            protected_geoms=protected,
            auto_repair=body.auto_repair,
            max_repair_rounds=body.max_repair_rounds,
        )
        return {**comparison, "ai_meta": {
            "model": proposal["model"],
            "usage": proposal["usage"],
            "zero_coordinates_verified": proposal["zero_coordinates_verified"],
        }}
    except ContractError as exc:
        status = 403 if str(exc) == "OUTBOUND_CONSENT_REQUIRED" else 422
        raise HTTPException(status, str(exc)) from exc
    except (StoreError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/white-model-preview")
def post_massing_white_model(body: MassingWhiteModelBody):
    engine, folder = _project_folder(body.project_id)
    parcel, _ = _resolve_parcel(engine, body.project_id, folder, body.parcel_ref)
    try:
        png_bytes, _meta = render_massing_white_model(
            engine,
            body.project_id,
            parcel["geometry"],
            body.massing_fc,
            mode=body.mode,
            view_preset=body.view_preset,
            width=body.width,
            height=body.height,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Content-Disposition": f'inline; filename="s4-white-model-{body.parcel_ref}.png"'},
    )


@router.post("/save")
def post_save_massing_study(body: MassingSaveBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, folder):
        try:
            return MassingStudyStore(folder, body.project_id).save_study(
                parcel_ref=body.parcel_ref,
                parcel_name=body.parcel_name,
                origin=body.origin,
                conditions=body.conditions,
                comparison=body.comparison,
                boundary_revision=body.boundary_revision,
                project_version=body.project_version,
                register_tree=body.register_tree,
                title=body.title,
                selected_variant=body.selected_variant,
            )
        except StoreError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc


@router.get("/studies")
def get_massing_studies(project_id: str, limit: int = 30) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, folder):
        return {"project_id": project_id, "items": MassingStudyStore(folder, project_id).list_studies(limit=limit)}
