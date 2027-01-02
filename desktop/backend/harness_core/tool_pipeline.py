"""5-Stage ToolExecutionPipeline with monotonic pre-execute guards, hygiene clipping, and audit logging.

Stages:
1. Strict JSON Schema validation (`additionalProperties: False`, required keys, types, ranges).
2. Monotonic pre-execute guards (`deny` > `ask` > `approve` > `abstain`):
   - `course_policy_guard`
   - `session_visibility_guard`
   - `readonly_workspace_guard`
   - `permission_preset_guard`
3. Bounded timeout & error-contained tool execution.
4. Post-execute hygiene: extract `overlay_geojson`, strip raw coordinate rings from LLM-facing
   output (`overlay_summary` + `receipt_id`), and enforce the 12,000-char cap.
5. Persistent audit event via `UsageLedgerStore.record_event` + structured JSON log.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence, Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from copy import deepcopy
from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
from time import perf_counter
from typing import Any, Literal
from uuid import uuid4

from desktop.backend.harness_core.observability import UsageLedgerStore, emit_structured_log
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolRegistry,
    ToolRisk,
    ToolValidationError,
    validate_json_arguments,
)

PermissionPreset = Literal["balanced", "read_only", "auto_sandbox"]
GuardDecision = Literal["approve", "deny", "ask", "abstain"]

ALLOWED_PERMISSION_PRESETS: frozenset[str] = frozenset({"balanced", "read_only", "auto_sandbox"})
MAX_LLM_TOOL_OUTPUT_CHARS = 12_000
DEFAULT_TOOL_TIMEOUT_S = 60.0

_DECISION_RANK: dict[str, int] = {
    "abstain": 0,
    "approve": 1,
    "ask": 2,
    "deny": 3,
}


@dataclass(frozen=True)
class GuardOutcome:
    decision: GuardDecision
    reason_code: str = "OK"
    message: str = ""
    guard_name: str = ""


def merge_guard_outcomes(outcomes: Sequence[GuardOutcome]) -> GuardOutcome:
    """Monotonic precedence merge: deny > ask > approve > abstain."""
    chosen = GuardOutcome("approve", "OK", "", "default")
    best_rank = 0
    for outcome in outcomes:
        rank = _DECISION_RANK.get(outcome.decision, 3)
        if rank > best_rank:
            best_rank = rank
            chosen = outcome
    return chosen


def _resolve_course_template(ctx: ToolContext) -> dict[str, Any] | None:
    if isinstance(ctx.course_policy, dict):
        if "template" in ctx.course_policy and isinstance(ctx.course_policy["template"], dict):
            return ctx.course_policy["template"]
        return ctx.course_policy
    try:
        from desktop.backend.harness_s5.course_templates import CourseTemplateStore

        if ctx.project_dir and Path(ctx.project_dir).exists():
            rec = CourseTemplateStore(ctx.project_dir, ctx.project_id).get_template()
            if isinstance(rec, dict) and isinstance(rec.get("template"), dict):
                return rec["template"]
    except Exception:
        return None
    return None


def course_policy_guard(
    tool: ToolDef,
    arguments: dict[str, Any],
    ctx: ToolContext,
    effective_risk: ToolRisk,
) -> GuardOutcome:
    """Enforce Teacher Course Brief Template policy (`manual_only` and `enabled_skills`)."""
    tpl = _resolve_course_template(ctx)
    if not tpl:
        return GuardOutcome("abstain", "NO_COURSE_TEMPLATE", "", "course_policy_guard")

    allowed_ai_modes = [str(m) for m in (tpl.get("allowed_ai_modes") or [])]
    if allowed_ai_modes and set(allowed_ai_modes) == {"manual_only"}:
        return GuardOutcome(
            "deny",
            "COURSE_POLICY_VIOLATION",
            "当前课程任务书锁定仅手工模式（manual_only），禁止自动工具执行。",
            "course_policy_guard",
        )

    if tool.skill_gate:
        enabled_skills = [str(s) for s in (tpl.get("enabled_skills") or [])]
        if enabled_skills and tool.skill_gate not in enabled_skills:
            return GuardOutcome(
                "deny",
                "COURSE_POLICY_VIOLATION",
                f"当前课程任务书未启用技能 '{tool.skill_gate}'，已阻止工具 '{tool.name}'。",
                "course_policy_guard",
            )

    if effective_risk != "read_only":
        locked_crs = (tpl.get("scope_policy") or {}).get("locked_crs_modes") or []
        req_crs = arguments.get("crs_mode")
        if locked_crs and req_crs and str(req_crs) not in locked_crs:
            return GuardOutcome(
                "deny",
                "COURSE_POLICY_VIOLATION",
                f"当前课程任务书锁定坐标系模式 {locked_crs}，不允许 '{req_crs}'。",
                "course_policy_guard",
            )

    return GuardOutcome("abstain", "OK", "", "course_policy_guard")


def session_visibility_guard(
    tool: ToolDef,
    arguments: dict[str, Any],
    ctx: ToolContext,
    turn_snapshot: AbstractSet[str] | None,
) -> GuardOutcome:
    """Ensure the called tool was authorized and visible in the current turn snapshot."""
    if turn_snapshot is not None:
        if tool.name not in turn_snapshot:
            return GuardOutcome(
                "deny",
                "TOOL_NOT_VISIBLE_IN_TURN",
                f"工具 '{tool.name}' 不在当前轮次可见工具快照中，请先调用 load_tool_pack 加载对应工具包。",
                "session_visibility_guard",
            )
        return GuardOutcome("abstain", "OK", "", "session_visibility_guard")

    if ctx.agent_tools is not None and not ctx.agent_tools.is_visible(tool.name):
        return GuardOutcome(
            "deny",
            "TOOL_NOT_VISIBLE_IN_SESSION",
            f"工具 '{tool.name}' 尚未挂载到当前会话，请先调用 load_tool_pack。",
            "session_visibility_guard",
        )
    return GuardOutcome("abstain", "OK", "", "session_visibility_guard")


def readonly_workspace_guard(
    tool: ToolDef,
    arguments: dict[str, Any],
    ctx: ToolContext,
    effective_risk: ToolRisk,
) -> GuardOutcome:
    """Guarantee workspace.duckdb is never targeted for mutation and block path traversal."""
    for key, val in arguments.items():
        if isinstance(val, str):
            low = val.lower()
            if effective_risk != "read_only" and "workspace.duckdb" in low:
                return GuardOutcome(
                    "deny",
                    "WORKSPACE_READONLY_VIOLATION",
                    "workspace.duckdb 严格只读，禁止写入或覆盖。",
                    "readonly_workspace_guard",
                )
            if key in ("output_path", "export_path", "dem_path", "layer_name") and (".." in val or "\x00" in val):
                return GuardOutcome(
                    "deny",
                    "UNSAFE_PATH_ARGUMENT",
                    f"参数 '{key}' 包含非法路径片段。",
                    "readonly_workspace_guard",
                )
    return GuardOutcome("abstain", "OK", "", "readonly_workspace_guard")


def permission_preset_guard(
    tool: ToolDef,
    arguments: dict[str, Any],
    ctx: ToolContext,
    effective_risk: ToolRisk,
    *,
    call_id: str | None = None,
    approved: bool = False,
) -> GuardOutcome:
    """Apply session-pinned permission preset (balanced | read_only | auto_sandbox)."""
    preset = str(ctx.permission_preset or "balanced").strip()
    if preset not in ALLOWED_PERMISSION_PRESETS:
        return GuardOutcome(
            "deny",
            "INVALID_PERMISSION_PRESET",
            f"未知权限预设: {preset}",
            "permission_preset_guard",
        )

    if effective_risk == "read_only":
        return GuardOutcome("approve", "READ_ONLY_AUTO_APPROVED", "", "permission_preset_guard")

    if preset == "read_only":
        return GuardOutcome(
            "deny",
            "READ_ONLY_PRESET_DENIED",
            f"当前会话锁定为只读勘察模式（read_only），禁止执行 {effective_risk} 类工具 '{tool.name}'。",
            "permission_preset_guard",
        )

    is_explicitly_approved = approved or (call_id is not None and call_id in ctx.approved_call_ids)
    if is_explicitly_approved:
        return GuardOutcome("approve", "HUMAN_APPROVED", "", "permission_preset_guard")

    if preset == "auto_sandbox":
        if effective_risk in ("proposal_write", "workspace_write"):
            return GuardOutcome(
                "approve",
                "AUTO_SANDBOX_PROPOSAL_APPROVED",
                "",
                "permission_preset_guard",
            )
        # external_write (e.g. stage11_phasing_sync commit) & paid_media ALWAYS ask
        return GuardOutcome(
            "ask",
            "APPROVAL_REQUIRED_EXTERNAL_OR_PAID",
            f"工具 '{tool.name}' 风险级别为 {effective_risk}，即使在沙箱自动模式下仍需人工确认。",
            "permission_preset_guard",
        )

    # balanced (default): all non-read_only tools require human approval
    if tool.requires_approval_in_balanced or effective_risk in (
        "proposal_write",
        "workspace_write",
        "external_write",
        "paid_media",
    ):
        return GuardOutcome(
            "ask",
            "APPROVAL_REQUIRED",
            f"平衡审批模式下，执行 {effective_risk} 类工具 '{tool.name}' 需先获得人工确认。",
            "permission_preset_guard",
        )
    return GuardOutcome("approve", "OK", "", "permission_preset_guard")


def _extract_coords_bbox(obj: Any, acc: list[float]) -> None:
    """Accumulate [minx, miny, maxx, maxy] from nested GeoJSON coordinates."""
    if isinstance(obj, (list, tuple)):
        if len(obj) >= 2 and isinstance(obj[0], (int, float)) and isinstance(obj[1], (int, float)):
            x, y = float(obj[0]), float(obj[1])
            if math.isfinite(x) and math.isfinite(y):
                if not acc:
                    acc.extend([x, y, x, y])
                else:
                    acc[0] = min(acc[0], x)
                    acc[1] = min(acc[1], y)
                    acc[2] = max(acc[2], x)
                    acc[3] = max(acc[3], y)
        else:
            for item in obj:
                _extract_coords_bbox(item, acc)


def summarize_overlay_geojson(overlay: dict[str, Any]) -> dict[str, Any]:
    """Build a compact metadata summary `{feature_count, layers, bbox}` for a GeoJSON FeatureCollection."""
    features = overlay.get("features") if isinstance(overlay, dict) else None
    if not isinstance(features, list):
        return {"feature_count": 0, "layers": [], "bbox": None}
    layers: list[str] = []
    seen_layers: set[str] = set()
    bbox: list[float] = []
    for feat in features:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties") if isinstance(feat.get("properties"), dict) else {}
        layer = props.get("layer") or props.get("kind") or props.get("op")
        if layer is not None:
            lstr = str(layer)
            if lstr not in seen_layers:
                seen_layers.add(lstr)
                layers.append(lstr)
        geom = feat.get("geometry")
        if isinstance(geom, dict) and "coordinates" in geom:
            _extract_coords_bbox(geom["coordinates"], bbox)
    rounded_bbox = [round(v, 6) for v in bbox] if len(bbox) == 4 else None
    return {
        "feature_count": len(features),
        "layers": layers[:20],
        "bbox": rounded_bbox,
    }


def _strip_geometry_rings(obj: Any, *, depth: int = 0) -> Any:
    """Recursively replace raw GeoJSON coordinate rings & FeatureCollections in LLM-facing payload."""
    if depth > 8:
        return "[truncated]"
    if isinstance(obj, dict):
        # Replace GeoJSON FeatureCollection inline with compact summary
        if obj.get("type") == "FeatureCollection" and isinstance(obj.get("features"), list):
            return {"_omitted_geojson": True, **summarize_overlay_geojson(obj)}
        # Replace raw GeoJSON geometry coordinates
        if "coordinates" in obj and isinstance(obj.get("type"), str) and obj.get("type") in {
            "Point",
            "MultiPoint",
            "LineString",
            "MultiLineString",
            "Polygon",
            "MultiPolygon",
        }:
            bbox: list[float] = []
            _extract_coords_bbox(obj.get("coordinates"), bbox)
            return {
                "type": obj.get("type"),
                "coordinates_omitted": True,
                "bbox": [round(v, 6) for v in bbox] if len(bbox) == 4 else None,
            }
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k == "overlay_geojson":
                continue
            out[k] = _strip_geometry_rings(v, depth=depth + 1)
        return out
    if isinstance(obj, list):
        return [_strip_geometry_rings(item, depth=depth + 1) for item in obj]
    return obj


def _clip_llm_json(payload: dict[str, Any], max_chars: int) -> tuple[str, bool]:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(raw) <= max_chars:
        return raw, False

    envelope = {
        "status": payload.get("status", "ok"),
        "reason_code": payload.get("reason_code", "OK"),
        "receipt_id": payload.get("receipt_id"),
        "overlay_summary": payload.get("overlay_summary"),
        "truncated": True,
        "original_chars": len(raw),
        "preview": "",
    }
    overhead = len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), default=str))
    budget = max(64, max_chars - overhead - 16)
    envelope["preview"] = raw[:budget]
    clipped = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), default=str)
    while len(clipped) > max_chars and budget > 16:
        budget = max(16, budget - (len(clipped) - max_chars) - 16)
        envelope["preview"] = raw[:budget]
        clipped = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(clipped) > max_chars:
        clipped = clipped[:max_chars]
    return clipped, True


class ToolExecutionPipeline:
    """5-stage deterministic execution pipeline for all L5-A agent tools."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_llm_output_chars: int = MAX_LLM_TOOL_OUTPUT_CHARS,
        default_timeout_s: float = DEFAULT_TOOL_TIMEOUT_S,
        extra_guards: Sequence[Callable[[ToolDef, dict[str, Any], ToolContext, ToolRisk], GuardOutcome]] = (),
    ) -> None:
        self.registry = registry
        self.max_llm_output_chars = max(512, int(max_llm_output_chars))
        self.default_timeout_s = max(1.0, float(default_timeout_s))
        self.extra_guards = tuple(extra_guards)

    def evaluate_guards(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        ctx: ToolContext,
        *,
        turn_snapshot: AbstractSet[str] | None = None,
        call_id: str | None = None,
        approved: bool = False,
    ) -> dict[str, Any]:
        tool = self.registry.get(tool_name)
        if tool is None:
            return {
                "decision": "deny",
                "reason_code": "UNKNOWN_TOOL",
                "message": f"未注册工具: {tool_name}",
                "risk_level": "read_only",
                "guard_trace": [],
            }
        args = arguments if isinstance(arguments, dict) else {}
        effective_risk = tool.effective_risk(args)

        outcomes: list[GuardOutcome] = [
            course_policy_guard(tool, args, ctx, effective_risk),
            session_visibility_guard(tool, args, ctx, turn_snapshot),
            readonly_workspace_guard(tool, args, ctx, effective_risk),
            permission_preset_guard(tool, args, ctx, effective_risk, call_id=call_id, approved=approved),
        ]
        for g in self.extra_guards:
            outcomes.append(g(tool, args, ctx, effective_risk))

        merged = merge_guard_outcomes(outcomes)
        return {
            "decision": merged.decision,
            "reason_code": merged.reason_code,
            "message": merged.message,
            "guard_name": merged.guard_name,
            "risk_level": effective_risk,
            "guard_trace": [
                {
                    "guard": o.guard_name,
                    "decision": o.decision,
                    "reason_code": o.reason_code,
                }
                for o in outcomes
            ],
        }

    def _audit(
        self,
        *,
        ctx: ToolContext,
        call_id: str,
        tool_name: str,
        pack_id: str | None,
        risk_level: str,
        status: str,
        guard_decision: str,
        reason_code: str,
        receipt_id: str | None,
        duration_ms: int,
    ) -> None:
        trace_id = ctx.trace_id or ctx.session_id or f"tr_{call_id}"
        payload = {
            "tool_name": tool_name,
            "pack_id": pack_id,
            "risk_level": risk_level,
            "status": status,
            "guard_decision": guard_decision,
            "reason_code": reason_code,
            "receipt_id": receipt_id,
            "turn_index": ctx.turn_index,
        }
        if not ctx.extra.get("skip_ledger_write") and ctx.project_dir and Path(ctx.project_dir).exists():
            try:
                UsageLedgerStore(ctx.project_dir, ctx.project_id).record_event(
                    trace_id=trace_id,
                    event_type="agent_tool_call",
                    run_id=ctx.session_id,
                    step_id=call_id,
                    level="INFO" if status in ("ok", "waiting_approval") else "WARNING",
                    duration_ms=duration_ms,
                    payload=payload,
                )
                return
            except Exception:
                pass
        emit_structured_log(
            "agent_tool_call",
            level=logging.INFO if status in ("ok", "waiting_approval") else logging.WARNING,
            trace_id=trace_id,
            project_id=ctx.project_id,
            skill_id="l5_agent_tool",
            call_id=call_id,
            duration_ms=duration_ms,
            **payload,
        )

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        ctx: ToolContext,
        *,
        turn_snapshot: AbstractSet[str] | None = None,
        call_id: str | None = None,
        approved: bool = False,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Run all 5 pipeline stages for a single tool invocation."""
        t0 = perf_counter()
        cid = call_id or f"call_{uuid4().hex[:12]}"
        tool = self.registry.get(tool_name)
        if tool is None:
            dur = max(0, int(round((perf_counter() - t0) * 1000.0)))
            res = {"status": "error", "reason_code": "UNKNOWN_TOOL", "message": f"未知工具: {tool_name}"}
            llm_content, truncated = _clip_llm_json(res, self.max_llm_output_chars)
            self._audit(
                ctx=ctx,
                call_id=cid,
                tool_name=tool_name,
                pack_id=None,
                risk_level="read_only",
                status="error",
                guard_decision="deny",
                reason_code="UNKNOWN_TOOL",
                receipt_id=None,
                duration_ms=dur,
            )
            return {
                "call_id": cid,
                "tool_name": tool_name,
                "pack_id": None,
                "risk_level": "read_only",
                "status": "error",
                "guard_decision": "deny",
                "reason_code": "UNKNOWN_TOOL",
                "receipt_id": None,
                "result": res,
                "llm_result": res,
                "llm_content": llm_content,
                "overlay_geojson": None,
                "overlay_summary": None,
                "artifact_images": [],
                "estimated_cost_cny": 0.0,
                "duration_ms": dur,
                "truncated": truncated,
            }

        # Stage 1: Strict JSON Schema validation
        try:
            clean_args = validate_json_arguments(tool.input_schema, arguments)
        except ToolValidationError as exc:
            dur = max(0, int(round((perf_counter() - t0) * 1000.0)))
            res = {
                "status": "error",
                "reason_code": exc.code,
                "message": exc.detail,
            }
            llm_content, truncated = _clip_llm_json(res, self.max_llm_output_chars)
            self._audit(
                ctx=ctx,
                call_id=cid,
                tool_name=tool.name,
                pack_id=tool.pack_id,
                risk_level=tool.risk_level,
                status="error",
                guard_decision="deny",
                reason_code=exc.code,
                receipt_id=None,
                duration_ms=dur,
            )
            return {
                "call_id": cid,
                "tool_name": tool.name,
                "pack_id": tool.pack_id,
                "risk_level": tool.risk_level,
                "status": "error",
                "guard_decision": "deny",
                "reason_code": exc.code,
                "receipt_id": None,
                "result": res,
                "llm_result": res,
                "llm_content": llm_content,
                "overlay_geojson": None,
                "overlay_summary": None,
                "artifact_images": [],
                "estimated_cost_cny": float(tool.estimated_cost_cny or 0.0),
                "duration_ms": dur,
                "truncated": truncated,
            }

        # Stage 2: Monotonic pre-execute guards
        guard_info = self.evaluate_guards(
            tool.name,
            clean_args,
            ctx,
            turn_snapshot=turn_snapshot,
            call_id=cid,
            approved=approved,
        )
        decision: str = guard_info["decision"]
        effective_risk: str = guard_info["risk_level"]
        guard_reason: str = guard_info["reason_code"]
        guard_msg: str = guard_info["message"]

        if decision == "deny":
            dur = max(0, int(round((perf_counter() - t0) * 1000.0)))
            res = {
                "status": "blocked",
                "reason_code": guard_reason,
                "message": guard_msg,
                "guard_name": guard_info.get("guard_name"),
            }
            llm_content, truncated = _clip_llm_json(res, self.max_llm_output_chars)
            self._audit(
                ctx=ctx,
                call_id=cid,
                tool_name=tool.name,
                pack_id=tool.pack_id,
                risk_level=effective_risk,
                status="blocked",
                guard_decision="deny",
                reason_code=guard_reason,
                receipt_id=None,
                duration_ms=dur,
            )
            return {
                "call_id": cid,
                "tool_name": tool.name,
                "pack_id": tool.pack_id,
                "risk_level": effective_risk,
                "status": "blocked",
                "guard_decision": "deny",
                "reason_code": guard_reason,
                "receipt_id": None,
                "result": res,
                "llm_result": res,
                "llm_content": llm_content,
                "overlay_geojson": None,
                "overlay_summary": None,
                "artifact_images": [],
                "ui_actions": [],
                "interactive_card": None,
                "estimated_cost_cny": float(tool.estimated_cost_cny or 0.0),
                "duration_ms": dur,
                "truncated": truncated,
            }

        # Stage 2.5: 0->1 Workflow Milestone Prerequisite Check
        if tool.requires_milestones:
            from desktop.backend.harness_core.workflow_graph import (
                check_milestones,
                compute_project_readiness,
            )

            readiness = compute_project_readiness(
                ctx.project_id,
                engine=ctx.engine,
                project_dir=ctx.project_dir,
            )
            ms_check = check_milestones(tool.requires_milestones, readiness)
            if not ms_check.get("ok"):
                dur = max(0, int(round((perf_counter() - t0) * 1000.0)))
                ui_actions = list(ms_check.get("ui_actions") or [])
                interactive_card = ms_check.get("interactive_card")
                res = {
                    "status": "prerequisite_unmet",
                    "reason_code": "PREREQUISITE_UNMET",
                    "message": ms_check.get("message", "前置工作流条件未满足"),
                    "missing_milestone": ms_check.get("missing_milestone"),
                    "missing_milestones": ms_check.get("missing_milestones") or [],
                    "can_auto_resolve_tools": ms_check.get("can_auto_resolve_tools") or [],
                    "ui_actions": ui_actions,
                    "interactive_card": interactive_card,
                }
                llm_content, truncated = _clip_llm_json(res, self.max_llm_output_chars)
                self._audit(
                    ctx=ctx,
                    call_id=cid,
                    tool_name=tool.name,
                    pack_id=tool.pack_id,
                    risk_level=effective_risk,
                    status="prerequisite_unmet",
                    guard_decision="deny",
                    reason_code="PREREQUISITE_UNMET",
                    receipt_id=None,
                    duration_ms=dur,
                )
                return {
                    "call_id": cid,
                    "tool_name": tool.name,
                    "pack_id": tool.pack_id,
                    "risk_level": effective_risk,
                    "status": "prerequisite_unmet",
                    "guard_decision": "deny",
                    "reason_code": "PREREQUISITE_UNMET",
                    "receipt_id": None,
                    "result": res,
                    "llm_result": res,
                    "llm_content": llm_content,
                    "overlay_geojson": None,
                    "overlay_summary": None,
                    "artifact_images": [],
                    "ui_actions": ui_actions,
                    "interactive_card": interactive_card,
                    "estimated_cost_cny": float(tool.estimated_cost_cny or 0.0),
                    "duration_ms": dur,
                    "truncated": truncated,
                }

        if decision == "ask":
            dur = max(0, int(round((perf_counter() - t0) * 1000.0)))
            preview = f"待审批：{tool.title}（{tool.name}，风险级别：{effective_risk}）"
            res = {
                "status": "waiting_approval",
                "reason_code": guard_reason,
                "message": guard_msg,
                "preview_summary": preview,
                "arguments": clean_args,
                "estimated_cost_cny": float(tool.estimated_cost_cny or 0.0),
            }
            llm_content, truncated = _clip_llm_json(res, self.max_llm_output_chars)
            self._audit(
                ctx=ctx,
                call_id=cid,
                tool_name=tool.name,
                pack_id=tool.pack_id,
                risk_level=effective_risk,
                status="waiting_approval",
                guard_decision="ask",
                reason_code=guard_reason,
                receipt_id=None,
                duration_ms=dur,
            )
            return {
                "call_id": cid,
                "tool_name": tool.name,
                "pack_id": tool.pack_id,
                "risk_level": effective_risk,
                "status": "waiting_approval",
                "guard_decision": "ask",
                "reason_code": guard_reason,
                "receipt_id": None,
                "result": res,
                "llm_result": res,
                "llm_content": llm_content,
                "overlay_geojson": None,
                "overlay_summary": None,
                "artifact_images": [],
                "estimated_cost_cny": float(tool.estimated_cost_cny or 0.0),
                "duration_ms": dur,
                "truncated": truncated,
            }

        # Stage 3: Bounded timeout & error-contained execution
        eff_timeout = self.default_timeout_s if timeout_s is None else max(0.05, float(timeout_s))
        raw_result: dict[str, Any]
        try:
            if timeout_s is not None:
                # Use bounded worker thread when explicit timeout_s is requested
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(tool.handler, ctx, clean_args)
                    out = fut.result(timeout=eff_timeout)
            else:
                out = tool.handler(ctx, clean_args)
            if isinstance(out, dict):
                raw_result = dict(out)
            else:
                raw_result = {"status": "ok", "reason_code": "OK", "value": out}
        except FuturesTimeoutError:
            raw_result = {
                "status": "error",
                "reason_code": "TOOL_TIMEOUT",
                "message": f"工具 '{tool.name}' 执行超时（>{eff_timeout:.1f}s）。",
            }
        except Exception as exc:
            err_code = getattr(exc, "code", None) or "TOOL_EXECUTION_ERROR"
            raw_result = {
                "status": "error",
                "reason_code": str(err_code),
                "message": f"{type(exc).__name__}: {exc}"[:300],
            }

        # Stage 4: Post-execute hygiene (extract overlay_geojson, strip rings, enforce 12_000-char cap)
        status = str(raw_result.get("status") or "ok")
        reason_code = str(raw_result.get("reason_code") or ("OK" if status == "ok" else status.upper()))
        receipt_id = str(
            raw_result.get("receipt_id")
            or raw_result.get("artifact_ref")
            or f"rcpt_{tool.name[:12]}_{uuid4().hex[:10]}"
        )
        raw_result.setdefault("status", status)
        raw_result.setdefault("reason_code", reason_code)
        raw_result["receipt_id"] = receipt_id

        overlay_geojson: dict[str, Any] | None = None
        overlay_summary: dict[str, Any] | None = None
        if isinstance(raw_result.get("overlay_geojson"), dict):
            overlay_geojson = deepcopy(raw_result["overlay_geojson"])
            overlay_summary = summarize_overlay_geojson(overlay_geojson)

        artifact_images = list(raw_result.get("artifact_images") or [])
        ui_actions = [
            dict(a)
            for a in (raw_result.get("ui_actions") or [])
            if isinstance(a, dict) and a.get("kind")
        ]
        interactive_card = (
            deepcopy(raw_result["interactive_card"])
            if isinstance(raw_result.get("interactive_card"), dict)
            else None
        )

        # Stage 4b: Fail-safe auto-capture of 300 DPI PNG + SVG figure for visual/analytical tools
        figure_meta: dict[str, Any] | None = None
        if status not in ("error", "denied", "waiting_approval") and ctx.project_dir:
            try:
                from desktop.backend.harness_figures import maybe_record_tool_figure
                fig_rec = maybe_record_tool_figure(
                    project_dir=ctx.project_dir,
                    project_id=ctx.project_id,
                    tool_name=tool.name,
                    raw_result=raw_result,
                    overlay_geojson=overlay_geojson,
                    receipt_id=receipt_id,
                    origin="ai",
                )
                if fig_rec is not None:
                    figure_meta = {
                        "figure_id": fig_rec["figure_id"],
                        "seq_no": fig_rec["seq_no"],
                        "title": fig_rec["title"],
                        "png_url": fig_rec["png_url"],
                        "svg_url": fig_rec["svg_url"],
                        "has_svg": fig_rec["has_svg"],
                    }
                    raw_result["figure"] = figure_meta
            except Exception:
                figure_meta = None

        llm_result = _strip_geometry_rings(raw_result)
        if not isinstance(llm_result, dict):
            llm_result = {"status": status, "reason_code": reason_code, "receipt_id": receipt_id}
        llm_result["receipt_id"] = receipt_id
        if figure_meta is not None:
            llm_result["figure"] = figure_meta
        if overlay_summary is not None:
            llm_result["overlay_summary"] = overlay_summary

        llm_content, truncated = _clip_llm_json(llm_result, self.max_llm_output_chars)
        dur = max(0, int(round((perf_counter() - t0) * 1000.0)))

        # Stage 5: Audit ledger + structured log
        self._audit(
            ctx=ctx,
            call_id=cid,
            tool_name=tool.name,
            pack_id=tool.pack_id,
            risk_level=effective_risk,
            status=status,
            guard_decision="approve",
            reason_code=reason_code,
            receipt_id=receipt_id,
            duration_ms=dur,
        )

        return {
            "call_id": cid,
            "tool_name": tool.name,
            "pack_id": tool.pack_id,
            "risk_level": effective_risk,
            "status": status,
            "guard_decision": "approve",
            "reason_code": reason_code,
            "receipt_id": receipt_id,
            "result": raw_result,
            "llm_result": llm_result,
            "llm_content": llm_content,
            "overlay_geojson": overlay_geojson,
            "overlay_summary": overlay_summary,
            "artifact_images": artifact_images,
            "ui_actions": ui_actions,
            "interactive_card": interactive_card,
            "estimated_cost_cny": float(tool.estimated_cost_cny or 0.0),
            "duration_ms": dur,
            "truncated": truncated,
        }
