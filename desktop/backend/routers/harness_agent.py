"""L5-A Autonomous Planning Agent HTTP & SSE Router (`/api/v1/harness-core/agent`).

Every route enforces `Depends(verify_session_token)` and `active_project(project_id)`.
Strictly rejects `ollama_local` (not exposed in L5-A routes/UI; default model is `gemini-helium`).
"""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import sse_response, verify_session_token
from desktop.backend.harness_core.agent_loop import (
    AutonomousAgentRuntime,
    DEFAULT_MAX_TURNS,
    MAX_CONFIGURABLE_TURNS,
    get_tool_catalog_payload,
)
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_sp1.store import StoreError

router = APIRouter(
    prefix="/api/v1/harness-core/agent",
    tags=["harness-agent"],
    dependencies=[Depends(verify_session_token)],
)

AgentMode = Literal["general", "urban_renewal", "parcel_massing", "rural_village"]
PermissionPreset = Literal["balanced", "read_only", "auto_sandbox"]
AgentProviderMode = Literal["auto", "gemini_direct", "urbandraw_relay", "deepseek", "custom_openai"]
ApprovalDecision = Literal["approve", "approve_modified", "deny"]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UiContextBody(StrictBody):
    active_view: str | None = Field(default=None, max_length=64)
    active_tab: str | None = Field(default=None, max_length=64)
    active_stage: str | None = Field(default=None, max_length=32)
    selected_plot_id: str | None = Field(default=None, max_length=64)
    active_draw_mode: str | None = Field(default=None, max_length=32)
    map_zoom: float | None = Field(default=None, ge=0.0, le=24.0)


class AgentSessionCreateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    title: str | None = Field(default=None, max_length=120)
    mode: AgentMode = "general"
    permission_preset: PermissionPreset = "balanced"
    provider_mode: AgentProviderMode = "auto"
    model: str | None = Field(default=None, max_length=128)
    thinking_level: str | None = Field(default=None, max_length=32)
    enable_vision_inspect: StrictBool = True
    max_turns: int | None = Field(default=DEFAULT_MAX_TURNS, ge=1, le=MAX_CONFIGURABLE_TURNS)
    soft_budget_cny: float | None = Field(default=None, gt=0)
    max_budget_cny: float | None = Field(default=None, gt=0)
    soft_turn_interval: int | None = Field(default=None, ge=1, le=200)
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False
    ui_context: UiContextBody | None = None


class AgentTurnBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    message: str | None = Field(default=None, max_length=16_000)
    continue_from_pause: StrictBool = False
    model: str | None = Field(default=None, max_length=120)
    thinking_level: str | None = Field(default=None, max_length=32)
    ui_context: UiContextBody | None = None


class AgentApproveBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    approval_id: str = Field(min_length=1, max_length=96)
    decision: ApprovalDecision
    modified_arguments: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=500)
    resume: StrictBool = True


class AgentCancelBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)


def _wrap_agent_errors(fn):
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


def _format_named_sse(event_name: str, data: dict[str, Any]) -> str:
    """Format an SSE frame compatible with both `event:` listeners and JSON `data:` parsers."""
    frame = {"event": event_name, "type": event_name, "data": data, **data}
    payload = json.dumps(frame, ensure_ascii=False, default=str)
    return f"event: {event_name}\ndata: {payload}\n\n"


@router.get("/tools/catalog")
def get_tools_catalog(project_id: str) -> dict[str, Any]:
    _engine, pid, _folder = active_project(project_id)
    return _wrap_agent_errors(lambda: get_tool_catalog_payload(pid))


@router.post("/sessions")
def post_create_session(body: AgentSessionCreateBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    return _wrap_agent_errors(
        lambda: runtime.create_session(
            title=body.title,
            mode=body.mode,
            permission_preset=body.permission_preset,
            provider_mode=body.provider_mode,
            model=body.model,
            thinking_level=body.thinking_level,
            enable_vision_inspect=body.enable_vision_inspect,
            max_turns=body.max_turns,
            soft_budget_cny=body.soft_budget_cny,
            max_budget_cny=body.max_budget_cny,
            soft_turn_interval=body.soft_turn_interval,
            allow_remote_summary=body.allow_remote_summary,
            public_data_confirmed=body.public_data_confirmed,
            ui_context=body.ui_context.model_dump(exclude_none=True) if body.ui_context is not None else None,
        )
    )


@router.get("/sessions")
def get_sessions(project_id: str, limit: int = 20) -> dict[str, Any]:
    engine, pid, folder = active_project(project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    items = _wrap_agent_errors(lambda: runtime.list_sessions(limit=limit))
    return {"project_id": pid, "items": items, "sessions": items}


@router.get("/sessions/{session_id}")
def get_session_detail(session_id: str, project_id: str) -> dict[str, Any]:
    engine, pid, folder = active_project(project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    return _wrap_agent_errors(lambda: runtime.get_session(session_id))


@router.post("/sessions/{session_id}/turn")
def post_session_turn(session_id: str, body: AgentTurnBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    return _wrap_agent_errors(
        lambda: runtime.run_turn(
            session_id,
            message=body.message,
            continue_from_pause=body.continue_from_pause,
            model=body.model,
            thinking_level=body.thinking_level,
            ui_context=body.ui_context.model_dump(exclude_none=True) if body.ui_context is not None else None,
        )
    )


@router.post("/sessions/{session_id}/turn/stream")
def post_session_turn_stream(session_id: str, body: AgentTurnBody):
    engine, pid, folder = active_project(body.project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    # Validate session existence and state eagerly before opening SSE stream
    _wrap_agent_errors(lambda: runtime.get_session(session_id))

    def _event_gen():
        try:
            for ev in runtime.run_turn_events(
                session_id,
                message=body.message,
                continue_from_pause=body.continue_from_pause,
                model=body.model,
                thinking_level=body.thinking_level,
                ui_context=body.ui_context.model_dump(exclude_none=True) if body.ui_context is not None else None,
            ):
                ev_name = str(ev.get("event") or "assistant_delta")
                ev_data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
                yield _format_named_sse(ev_name, ev_data)
        except (StoreError, ContractError) as exc:
            yield _format_named_sse(
                "error",
                {
                    "session_id": session_id,
                    "code": getattr(exc, "code", "AGENT_ERROR"),
                    "message": str(exc),
                },
            )
        except Exception as exc:
            yield _format_named_sse(
                "error",
                {
                    "session_id": session_id,
                    "code": "AGENT_INTERNAL_ERROR",
                    "message": str(exc),
                },
            )

    return sse_response(_event_gen())


@router.post("/sessions/{session_id}/approve")
def post_session_approve(session_id: str, body: AgentApproveBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    return _wrap_agent_errors(
        lambda: runtime.resolve_approval(
            session_id,
            approval_id=body.approval_id,
            decision=body.decision,
            modified_arguments=body.modified_arguments,
            note=body.note,
            resume=body.resume,
        )
    )


@router.post("/sessions/{session_id}/cancel")
def post_session_cancel(session_id: str, body: AgentCancelBody) -> dict[str, Any]:
    engine, pid, folder = active_project(body.project_id)
    runtime = AutonomousAgentRuntime(folder, pid, engine=engine)
    return _wrap_agent_errors(lambda: runtime.cancel_session(session_id))
