"""SP5 Harness router: S5 stakeholder negotiation, teacher course templates, student audit, and loopback read-only MCP."""
from __future__ import annotations

from contextlib import contextmanager
from threading import Lock
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from desktop.backend.deps import verify_session_token
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.scope import active_project
from desktop.backend.harness_s5.course_templates import (
    CourseTemplateStore,
    build_default_course_template,
    build_student_submission_audit,
    export_course_template,
    parse_course_template,
)
from desktop.backend.harness_s5.negotiation import (
    NegotiationStore,
    evaluate_negotiation_round,
    mediate_negotiation_with_deepseek,
)
from desktop.backend.harness_s5.readonly_mcp import MCP_READONLY_TOOLS, ReadOnlyHarnessMCPServer
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.project_layer_settings import LayerConflict, _active_dir

router = APIRouter(
    prefix="/api/v1/harness-s5",
    tags=["harness-s5"],
    dependencies=[Depends(verify_session_token)],
)

# Process-level bounded read-only MCP audit log (persists across loopback HTTP RPC calls)
_MCP_AUDIT_LOCK = Lock()
_MCP_AUDIT_LOG: list[dict[str, Any]] = []


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DemandCreateBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    stakeholder_group: Literal["resident", "merchant", "government", "heritage_expert", "developer"]
    stakeholder_label: str = Field(min_length=1, max_length=80)
    target_stable_uid: str = Field(min_length=1, max_length=128)
    priority: Literal["must", "high", "normal"] = "high"
    intent: Literal["preserve", "open_access", "add_service", "limit_height", "business_vitality", "other"]
    summary: str = Field(min_length=1, max_length=240)
    evidence_ref: str | None = Field(default=None, max_length=128)


class NegotiationRoundBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    title: str = Field(default="多方诉求协商比选", min_length=1, max_length=120)
    variant_a_actions: list[dict[str, Any]] = Field(default_factory=list, max_length=60)
    variant_b_actions: list[dict[str, Any]] = Field(default_factory=list, max_length=60)
    save_round: StrictBool = True
    register_tree: StrictBool = True
    boundary_revision: str | None = None
    project_version: int | None = Field(default=None, ge=0)
    use_deepseek_mediation: StrictBool = False
    allow_remote_summary: StrictBool = False
    public_data_confirmed: StrictBool = False


class CourseTemplateImportBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    format: Literal["yaml", "json"] = "yaml"
    content: str = Field(min_length=2, max_length=20000)


class McpRpcBody(StrictBody):
    project_id: str = Field(min_length=1, max_length=96)
    rpc: dict[str, Any]


def _check_course_policy(
    folder,
    project_id: str,
    *,
    skill_id: str | None = None,
    ai_mode: str | None = None,
) -> None:
    try:
        from desktop.backend.harness_s5.course_templates import enforce_course_policy
    except ImportError:
        return
    try:
        enforce_course_policy(folder, project_id, skill_id=skill_id, ai_mode=ai_mode)
    except StoreError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc


@contextmanager
def _project_locked(project_id: str):
    engine, pid, _folder = active_project(project_id)
    with engine._get_project_lock(pid), engine._lock:
        try:
            folder = _active_dir(engine, pid)
        except (LayerConflict, OSError, ValueError, KeyError):
            raise HTTPException(409, "工程已切换，请刷新页面后重试。") from None
        yield engine, pid, folder


@router.get("/demands")
def get_demands(project_id: str) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        store = NegotiationStore(folder, pid)
        return {"project_id": pid, "demands": store.list_demands(), "rounds": store.list_rounds()}


@router.post("/demands")
def post_demand(body: DemandCreateBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        _check_course_policy(folder, pid, skill_id="negotiation")
        try:
            item = NegotiationStore(folder, pid).add_demand(
                stakeholder_group=body.stakeholder_group,
                stakeholder_label=body.stakeholder_label,
                target_stable_uid=body.target_stable_uid,
                priority=body.priority,
                intent=body.intent,
                summary=body.summary,
                evidence_ref=body.evidence_ref,
            )
            return {"status": "ok", "item": item}
        except StoreError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc


@router.post("/negotiation/evaluate")
def post_evaluate_negotiation(body: NegotiationRoundBody) -> dict[str, Any]:
    # Enforce course policy and snapshot demands under project lock, then release before optional DeepSeek call.
    with _project_locked(body.project_id) as (_engine, pid, folder):
        _check_course_policy(
            folder,
            pid,
            skill_id="negotiation",
            ai_mode="deepseek_redacted" if body.use_deepseek_mediation else None,
        )
        demands = NegotiationStore(folder, pid).list_demands()

    res = evaluate_negotiation_round(demands, body.variant_a_actions, body.variant_b_actions)
    mediation = None
    origin = "human"
    if body.use_deepseek_mediation:
        try:
            mediation = mediate_negotiation_with_deepseek(
                res, opt_in=body.allow_remote_summary, public_data=body.public_data_confirmed,
            )
            origin = "ai_edited"
        except ContractError as exc:
            status = 403 if str(exc) == "OUTBOUND_CONSENT_REQUIRED" else 422
            raise HTTPException(status, str(exc)) from exc
    res["mediation"] = mediation
    if body.save_round:
        with _project_locked(body.project_id) as (_engine, pid, folder):
            saved = NegotiationStore(folder, pid).save_round(
                title=body.title,
                origin=origin,
                result=res,
                register_tree=body.register_tree,
                boundary_revision=body.boundary_revision,
                project_version=body.project_version,
            )
            res["saved_round"] = saved
            from desktop.backend.harness_figures import maybe_record_tool_figure
            fig = maybe_record_tool_figure(
                project_dir=folder,
                project_id=pid,
                tool_name="evaluate_stakeholder_negotiation",
                raw_result=res,
                title_override=f"多方协商矩阵 · {body.title}",
                origin=origin,
            )
            if fig is not None:
                res["figure"] = fig
    return res


@router.get("/course-template")
def get_course_template(project_id: str, fmt: Literal["yaml", "json"] = "yaml") -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        saved = CourseTemplateStore(folder, pid).get_template()
    tpl = saved["template"] if saved else build_default_course_template()
    return {
        "project_id": pid,
        "is_custom": saved is not None,
        "template": tpl,
        "serialized": export_course_template(tpl, fmt=fmt),
        "format": fmt,
    }


@router.post("/course-template/import")
def post_import_course_template(body: CourseTemplateImportBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (_engine, pid, folder):
        try:
            parsed = parse_course_template(body.content, fmt=body.format)
            saved = CourseTemplateStore(folder, pid).save_template(parsed)
            return {
                "status": "ok",
                **saved,
                "serialized": export_course_template(saved["template"], fmt=body.format),
            }
        except (ValueError, StoreError) as exc:
            raise HTTPException(422, str(exc)) from exc


@router.get("/student-audit")
def get_student_audit(project_id: str) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, folder):
        return build_student_submission_audit(folder, pid)


@router.get("/mcp/tools")
def get_mcp_tools(project_id: str) -> dict[str, Any]:
    with _project_locked(project_id) as (_engine, pid, _folder):
        with _MCP_AUDIT_LOCK:
            audit_count = len(_MCP_AUDIT_LOG)
        return {
            "project_id": pid,
            "read_only": True,
            "tools": MCP_READONLY_TOOLS,
            "audit_log_count": audit_count,
        }


@router.post("/mcp/rpc")
def post_mcp_rpc(body: McpRpcBody) -> dict[str, Any]:
    with _project_locked(body.project_id) as (engine, pid, folder):
        srv = ReadOnlyHarnessMCPServer(
            folder,
            pid,
            engine=engine,
            audit_log=_MCP_AUDIT_LOG,
            audit_lock=_MCP_AUDIT_LOCK,
        )
        return srv.handle_request(body.rpc)
