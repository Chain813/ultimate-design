"""Pack 6 (`pack_strategy_collab`, 4 tools): strategy/sandbox, renewal balance, stakeholder negotiation, course policy."""
from __future__ import annotations

from typing import Any

from desktop.backend.harness_core.tool_packs import (
    is_num,
    make_receipt_id,
    open_workspace_ro,
    read_layer_features_ro,
    safe_json_loads,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_s5.readonly_mcp import _main_tables

PACK_STRATEGY_COLLAB = ToolPack(
    pack_id="pack_strategy_collab",
    title="策略沙盘与多方协同治理",
    description="读取 Stage 06/08 总体策略与用地沙盘、核算城市更新拆建平衡、评估多方利益相关者协商矩阵与课程任务书规范。",
    default_loaded_for_modes=(),
)


def _handle_inspect_strategy_and_sandbox(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    stages = [str(s) for s in (args.get("stages") or ["06", "07", "08"])]
    with open_workspace_ro(ctx) as (db, source):
        if db is None:
            return {
                "status": "insufficient_data",
                "reason_code": "WORKSPACE_UNAVAILABLE",
                "workspace_source": source,
                "records": {},
                "receipt_id": make_receipt_id("strategy"),
            }
        tables = _main_tables(db)
        if "stage_bus" not in tables:
            return {
                "status": "insufficient_data",
                "reason_code": "NO_STAGE_BUS",
                "records": {},
                "receipt_id": make_receipt_id("strategy"),
            }
        placeholders = ", ".join(["?"] * len(stages))
        rows = db.execute(
            f"SELECT stage_code, key, payload_json FROM stage_bus WHERE stage_code IN ({placeholders}) ORDER BY stage_code, key",
            stages,
        ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for sc, key, raw in rows:
            grouped.setdefault(str(sc), {})[str(key)] = safe_json_loads(raw, raw)

    if not grouped:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_STRATEGY_STAGE_DATA",
            "stages_checked": stages,
            "records": {},
            "receipt_id": make_receipt_id("strategy"),
        }
    return {
        "status": "ok",
        "reason_code": "OK",
        "stages_checked": stages,
        "record_count": sum(len(v) for v in grouped.values()),
        "records": grouped,
        "receipt_id": make_receipt_id("strategy"),
    }


def _handle_estimate_renewal_balance(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    existing_gfa = float(args["existing_gfa_m2"]) if is_num(args.get("existing_gfa_m2")) else None
    demolish_gfa = float(args["demolish_gfa_m2"]) if is_num(args.get("demolish_gfa_m2")) else None
    retain_gfa = float(args["retain_gfa_m2"]) if is_num(args.get("retain_gfa_m2")) else None
    new_build_gfa = float(args["new_build_gfa_m2"]) if is_num(args.get("new_build_gfa_m2")) else None
    max_demo_pct = float(args.get("max_demolition_ratio_pct", 20.0))
    parcel_area = float(args["parcel_area_m2"]) if is_num(args.get("parcel_area_m2")) else None
    phasing_years = int(args.get("phasing_years", 3))

    # Try inferring existing GFA from workspace.duckdb buildings if omitted
    if existing_gfa is None:
        bfeats, _ = read_layer_features_ro(ctx, "buildings", limit=500)
        gfa_sum = 0.0
        for f in bfeats:
            props = f.get("properties") or {}
            area = props.get("area_m2") or props.get("footprint_area_m2") or props.get("area")
            floors = props.get("floors")
            if is_num(area) and float(area) > 0 and is_num(floors) and float(floors) > 0:
                gfa_sum += float(area) * float(floors)
        if gfa_sum > 0:
            existing_gfa = round(gfa_sum, 2)

    # Strict missing-data honesty: NEVER divide by 0 or fabricate existing GFA denominator
    if existing_gfa is None or existing_gfa <= 0:
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_EXISTING_GFA_DENOMINATOR",
            "message": "缺少现状总建筑面积（existing_gfa_m2）分母，无法计算拆除率与拆建平衡（严禁补 0）。",
            "demolition_ratio_pct": None,
            "receipt_id": make_receipt_id("renewal_bal"),
        }

    if demolish_gfa is None and retain_gfa is None:
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_DEMOLISH_OR_RETAIN_GFA",
            "message": "请提供拟拆除建筑面积（demolish_gfa_m2）或拟保留建筑面积（retain_gfa_m2）。",
            "existing_gfa_m2": existing_gfa,
            "demolition_ratio_pct": None,
            "receipt_id": make_receipt_id("renewal_bal"),
        }

    if demolish_gfa is None and retain_gfa is not None:
        demolish_gfa = max(0.0, existing_gfa - retain_gfa)
    if retain_gfa is None and demolish_gfa is not None:
        retain_gfa = max(0.0, existing_gfa - demolish_gfa)
    if new_build_gfa is None:
        new_build_gfa = 0.0

    demo_ratio_pct = round(demolish_gfa / existing_gfa * 100.0, 2)
    post_total_gfa = round(retain_gfa + new_build_gfa, 2)
    net_gfa_delta = round(post_total_gfa - existing_gfa, 2)
    rebuild_ratio = round(new_build_gfa / demolish_gfa, 3) if demolish_gfa > 0 else None
    implied_far = round(post_total_gfa / parcel_area, 3) if (parcel_area and parcel_area > 0) else None
    annual_build_gfa = round(new_build_gfa / max(1, phasing_years), 2)
    within_demo_cap = demo_ratio_pct <= max_demo_pct + 1e-6

    return {
        "status": "ok" if within_demo_cap else "blocked",
        "reason_code": "OK" if within_demo_cap else "DEMOLITION_RATIO_EXCEEDED",
        "existing_gfa_m2": round(existing_gfa, 2),
        "demolish_gfa_m2": round(demolish_gfa, 2),
        "retain_gfa_m2": round(retain_gfa, 2),
        "new_build_gfa_m2": round(new_build_gfa, 2),
        "post_renewal_gfa_m2": post_total_gfa,
        "net_gfa_delta_m2": net_gfa_delta,
        "demolition_ratio_pct": demo_ratio_pct,
        "max_demolition_ratio_pct": max_demo_pct,
        "rebuild_to_demolish_ratio": rebuild_ratio,
        "implied_far": implied_far,
        "phasing_years": phasing_years,
        "annual_new_build_gfa_m2": annual_build_gfa,
        "receipt_id": make_receipt_id("renewal_bal"),
    }


def _handle_evaluate_stakeholder_negotiation(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_s5.negotiation import NegotiationStore, evaluate_negotiation_round

    demands = NegotiationStore(ctx.project_dir, ctx.project_id).list_demands()
    if not demands:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_STAKEHOLDER_DEMANDS",
            "demand_count": 0,
            "message": "harness-proposals.duckdb 中尚未录入利益相关者诉求。",
            "receipt_id": make_receipt_id("negotiation"),
        }

    va_actions = args.get("variant_a_actions") or []
    vb_actions = args.get("variant_b_actions") or []
    res = evaluate_negotiation_round(demands, va_actions, vb_actions)
    out = dict(res)
    out["demand_count"] = len(demands)
    out["receipt_id"] = make_receipt_id("negotiation")
    return out


def _handle_get_course_template_policy(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_s5.course_templates import (
        CourseTemplateStore,
        build_student_submission_audit,
    )

    rec = CourseTemplateStore(ctx.project_dir, ctx.project_id).get_template()
    include_audit = bool(args.get("include_submission_audit", False))
    audit = build_student_submission_audit(ctx.project_dir, ctx.project_id) if include_audit else None

    if rec is None:
        return {
            "status": "ok",
            "reason_code": "NO_ACTIVE_COURSE_TEMPLATE",
            "has_course_template": False,
            "template": None,
            "submission_audit": audit,
            "receipt_id": make_receipt_id("course_policy"),
        }
    return {
        "status": "ok",
        "reason_code": "OK",
        "has_course_template": True,
        "template": rec.get("template"),
        "updated_at": rec.get("updated_at"),
        "submission_audit": audit,
        "receipt_id": make_receipt_id("course_policy"),
    }


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_STRATEGY_COLLAB)

    registry.register_tool(
        ToolDef(
            name="inspect_strategy_and_sandbox",
            pack_id=PACK_STRATEGY_COLLAB.pack_id,
            title="读取总体策略与用地沙盘",
            description="只读查询 stage_bus 中 Stage 06/07/08 总体目标定位、策略矩阵与用地构成沙盘数据。",
            input_schema={
                "type": "object",
                "properties": {
                    "stages": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["06", "07", "08"]},
                        "minItems": 1,
                        "maxItems": 3,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_strategy_and_sandbox,
        )
    )

    registry.register_tool(
        ToolDef(
            name="estimate_renewal_balance",
            pack_id=PACK_STRATEGY_COLLAB.pack_id,
            title="核算城市更新拆建平衡",
            description="确定性核算拆除率、拆建比、净增建筑面积与分期建设强度；缺少现状建筑面积分母时返回 insufficient_data。",
            input_schema={
                "type": "object",
                "properties": {
                    "existing_gfa_m2": {"type": "number", "minimum": 1.0, "maximum": 100000000.0},
                    "demolish_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 100000000.0},
                    "retain_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 100000000.0},
                    "new_build_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 100000000.0},
                    "max_demolition_ratio_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "parcel_area_m2": {"type": "number", "minimum": 1.0, "maximum": 100000000.0},
                    "phasing_years": {"type": "integer", "minimum": 1, "maximum": 30},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_estimate_renewal_balance,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_stakeholder_negotiation",
            pack_id=PACK_STRATEGY_COLLAB.pack_id,
            title="评估多方利益相关者协商矩阵",
            description="基于 harness-proposals.duckdb 已登记的多方诉求，评估 A/B 方案动作的诉求响应率与冲突项。",
            input_schema={
                "type": "object",
                "properties": {
                    "variant_a_actions": {"type": "array", "maxItems": 100},
                    "variant_b_actions": {"type": "array", "maxItems": 100},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="negotiation",
            handler=_handle_evaluate_stakeholder_negotiation,
        )
    )

    registry.register_tool(
        ToolDef(
            name="get_course_template_policy",
            pack_id=PACK_STRATEGY_COLLAB.pack_id,
            title="查询课程任务书规范与人机署名",
            description="读取当前项目绑定的教师课程任务书策略（允许 AI 模式、启用技能、必备证据与成果），可选输出学生人机署名审计。",
            input_schema={
                "type": "object",
                "properties": {
                    "include_submission_audit": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_get_course_template_policy,
        )
    )
