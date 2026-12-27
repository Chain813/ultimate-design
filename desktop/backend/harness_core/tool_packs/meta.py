"""Pack 1 (`pack_meta`, 2 tools): dynamic tool pack loading and catalog search."""
from __future__ import annotations

from typing import Any

from desktop.backend.harness_core.tool_packs import make_receipt_id
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)

PACK_META = ToolPack(
    pack_id="pack_meta",
    title="元工具与动态挂载",
    description=(
        "始终挂载的元工具包：支持按需动态加载其余 14 个专业规划工具包与关键词检索全量 15 个工具包 / 88 项工具目录"
        "（单轮激活窗口上限 36 项，自动 LRU 换出旧工具包且始终保留元工具包）。"
    ),
    default_loaded_for_modes=("general", "urban_renewal", "parcel_massing", "rural_village"),
)


def _handle_load_tool_pack(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    agent_tools = ctx.agent_tools
    if agent_tools is None:
        return {
            "status": "error",
            "reason_code": "NO_AGENT_TOOL_REGISTRY",
            "message": "当前执行上下文未绑定 AgentToolRegistry，无法动态加载工具包。",
            "receipt_id": make_receipt_id("load_pack"),
        }

    requested: list[str] = []
    if args.get("pack_id"):
        requested.append(str(args["pack_id"]).strip())
    for pid in (args.get("pack_ids") or []):
        s = str(pid).strip()
        if s and s not in requested:
            requested.append(s)

    if not requested:
        available = [
            {"pack_id": p.pack_id, "title": p.title, "description": p.description}
            for p in agent_tools.registry.list_packs()
        ]
        return {
            "status": "error",
            "reason_code": "PACK_ID_REQUIRED",
            "message": "请提供 pack_id 或 pack_ids。",
            "available_packs": available,
            "receipt_id": make_receipt_id("load_pack"),
        }

    loaded_details: list[dict[str, Any]] = []
    loaded_in_batch: list[str] = []
    unknown: list[str] = []
    for pid in requested:
        try:
            detail = agent_tools.load_pack(pid)
            loaded_details.append(detail)
            if pid not in loaded_in_batch:
                loaded_in_batch.append(pid)
        except KeyError:
            unknown.append(pid)

    if unknown and not loaded_details:
        return {
            "status": "error",
            "reason_code": "UNKNOWN_PACK_ID",
            "unknown_pack_ids": unknown,
            "available_pack_ids": [p.pack_id for p in agent_tools.registry.list_packs()],
            "receipt_id": make_receipt_id("load_pack"),
        }

    final_loaded_packs = agent_tools.loaded_packs()
    final_loaded_set = set(final_loaded_packs)
    evicted_from_batch = [pid for pid in loaded_in_batch if pid not in final_loaded_set]
    note: str | None = None
    if evicted_from_batch:
        note = (
            f"受单轮激活窗口上限（{agent_tools.max_active_tools} 项工具）限制，"
            f"本批次较早加载的工具包已被 LRU 自动换出：{', '.join(evicted_from_batch)}；"
            "如需使用请分轮按需重新挂载。"
        )

    out: dict[str, Any] = {
        "status": "ok",
        "reason_code": "OK" if not unknown else "PARTIAL_PACK_LOAD",
        "loaded": loaded_details,
        "unknown_pack_ids": unknown,
        "loaded_packs": final_loaded_packs,
        "evicted_from_batch": evicted_from_batch,
        "max_active_tools": agent_tools.max_active_tools,
        "visible_tools": agent_tools.visible_names(),
        "total_visible": len(agent_tools.visible_names()),
        "receipt_id": make_receipt_id("load_pack"),
    }
    if note is not None:
        out["note"] = note
    return out


def _handle_search_tools(ctx: ToolContext, args: dict[str, Any], registry: ToolRegistry) -> dict[str, Any]:
    reg = ctx.agent_tools.registry if ctx.agent_tools is not None else registry
    query = str(args.get("query") or "").strip()
    limit = int(args.get("limit", 12))
    hits = reg.search(query, limit=limit)
    visible = set(ctx.agent_tools.visible_names()) if ctx.agent_tools is not None else set()
    for h in hits:
        h["currently_loaded"] = h["name"] in visible
    return {
        "status": "ok",
        "reason_code": "OK",
        "query": query,
        "hit_count": len(hits),
        "hits": hits,
        "available_packs": [
            {"pack_id": p.pack_id, "title": p.title, "tool_count": len(reg.list_tools(p.pack_id))}
            for p in reg.list_packs()
        ],
        "receipt_id": make_receipt_id("search_tools"),
    }


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_META)
    registry.register_tool(
        ToolDef(
            name="load_tool_pack",
            pack_id=PACK_META.pack_id,
            title="加载专业工具包",
            description=(
                "动态加载指定专业规划工具包到当前会话（支持全量 15 个工具包，包括 pack_perception、pack_diagnosis、"
                "pack_editing_massing、pack_statutory、pack_strategy_collab、pack_visual_delivery、"
                "pack_modeling_dcc、pack_reporting_media、pack_global_regulations、pack_district_economics_rural、"
                "pack_terrain_underground_infra、pack_urban_health_check、pack_planning_cartography、"
                "pack_l6_cognition_benchmark），受单轮 36 项激活窗口 LRU 自动管理，下一轮推理即可直接调用新挂载工具。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "pack_id": {"type": "string", "minLength": 1, "maxLength": 48},
                    "pack_ids": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 48},
                        "minItems": 1,
                        "maxItems": 8,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_load_tool_pack,
        )
    )
    registry.register_tool(
        ToolDef(
            name="search_tools",
            pack_id=PACK_META.pack_id,
            title="检索专业工具目录",
            description="按中英文关键词检索全量 15 个工具包 / 88 项城乡规划专业工具的名称、所属工具包与风险级别。",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 120},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=lambda ctx, args: _handle_search_tools(ctx, args, registry),
        )
    )
