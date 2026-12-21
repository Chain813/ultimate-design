"""L4 Harness Core HTTP Router (`/api/v1/harness-core`): providers, pipelines, durable orchestrator runs & cost ledger.

Every route enforces `Depends(verify_session_token)` and `active_project(project_id)`.
All durable state lives inside `<project_dir>/harness-proposals.duckdb`; `workspace.duckdb` is strictly read-only.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_core.gateway import list_available_providers
from desktop.backend.harness_core.observability import UsageLedgerStore
from desktop.backend.harness_core.orchestrator import (
    Orchestrator,
    _resolve_workspace_boundary_meta,
    list_pipelines,
)
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_sp1.store import StoreError

router = APIRouter(
    prefix="/api/v1/harness-core",
    tags=["harness-core"],
    dependencies=[Depends(verify_session_token)],
)

PipelineId = Literal["urban_renewal_full", "parcel_massing_compliance", "rural_village_plan", "custom"]
ProviderMode = Literal["auto", "deepseek", "urbandraw_relay", "ollama_local"]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrchestratorRunCreateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    pipeline_id: PipelineId = "urban_renewal_full"
    steps: list[str] | None = Field(default=None, max_length=16)
    title: str | None = Field(default=None, max_length=120)
    provider_mode: ProviderMode = "auto"
    pause_after_step: int | None = Field(default=None, ge=0, le=20)
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False
    config: dict[str, Any] = Field(default_factory=dict)


class OrchestratorResumeBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    pause_after_step: int | None = Field(default=None, ge=0, le=20)
    provider_mode: ProviderMode | None = None
    allow_remote_summary: StrictBool | None = None
    public_data_confirmed: StrictBool | None = None


class OrchestratorCancelBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)


def _wrap_core_errors(fn):
    try:
        return fn()
    except StoreError as exc:
        raise HTTPException(exc.status_code, detail=exc.code) from None
    except ContractError as exc:
        if exc.code == "OUTBOUND_CONSENT_REQUIRED":
            status = 403
        elif exc.code == "PROVIDER_TIMEOUT":
            status = 504
        elif exc.code.startswith("INVALID_"):
            status = 422
        else:
            status = 502
        raise HTTPException(status, detail=exc.code) from None


@router.get("/providers")
def get_providers(project_id: str) -> dict[str, Any]:
    _engine, pid, folder = active_project(project_id)
    return _wrap_core_errors(lambda: list_available_providers(folder=folder, project_id=pid))


@router.get("/pipelines")
def get_pipelines(project_id: str) -> dict[str, Any]:
    _engine, pid, _folder = active_project(project_id)
    return {"project_id": pid, **list_pipelines()}


@router.post("/runs")
def post_create_run(body: OrchestratorRunCreateBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    orch = Orchestrator(folder, pid, engine=engine)
    return _wrap_core_errors(
        lambda: orch.start_run(
            pipeline_id=body.pipeline_id,
            steps=body.steps,
            title=body.title,
            provider_mode=body.provider_mode,
            pause_after_step=body.pause_after_step,
            allow_remote_summary=body.allow_remote_summary,
            public_data_confirmed=body.public_data_confirmed,
            config=body.config,
        )
    )


@router.get("/runs")
def get_runs(project_id: str, limit: int = 20) -> dict[str, Any]:
    engine, pid, folder = active_project(project_id)
    cur_rev, cur_ver = _resolve_workspace_boundary_meta(engine, pid)
    orch = Orchestrator(folder, pid, engine=engine)
    items = _wrap_core_errors(
        lambda: orch.list_runs(
            limit=limit,
            current_boundary_revision=cur_rev,
            current_project_version=cur_ver,
        )
    )
    return {"project_id": pid, "items": items}


@router.get("/runs/{run_id}")
def get_run_detail(run_id: str, project_id: str) -> dict[str, Any]:
    engine, pid, folder = active_project(project_id)
    cur_rev, cur_ver = _resolve_workspace_boundary_meta(engine, pid)
    orch = Orchestrator(folder, pid, engine=engine)
    return _wrap_core_errors(
        lambda: orch.get_run(
            run_id,
            current_boundary_revision=cur_rev,
            current_project_version=cur_ver,
        )
    )


@router.post("/runs/{run_id}/resume")
def post_resume_run(run_id: str, body: OrchestratorResumeBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    orch = Orchestrator(folder, pid, engine=engine)
    return _wrap_core_errors(
        lambda: orch.resume_run(
            run_id,
            pause_after_step=body.pause_after_step,
            provider_mode=body.provider_mode,
            allow_remote_summary=body.allow_remote_summary,
            public_data_confirmed=body.public_data_confirmed,
        )
    )


@router.post("/runs/{run_id}/cancel")
def post_cancel_run(run_id: str, body: OrchestratorCancelBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    orch = Orchestrator(folder, pid, engine=engine)
    return _wrap_core_errors(lambda: orch.cancel_run(run_id))


@router.get("/ledger")
def get_ledger(project_id: str, limit_calls: int = 30, limit_events: int = 30) -> dict[str, Any]:
    _engine, pid, folder = active_project(project_id)
    return _wrap_core_errors(
        lambda: UsageLedgerStore(folder, pid).summary(
            limit_calls=limit_calls,
            limit_events=limit_events,
        )
    )
