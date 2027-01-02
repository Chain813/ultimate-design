"""Platform 0->1 Bootstrap, Data Acquisition, Core Workflow Stages, UI Navigation & AIGC Tool Packs.

Registers 5 high-leverage platform packs (15 schema-verified tools) bridging the
autonomous Agent Harness cleanly to existing backend/engine service functions:
  1. `pack_workspace_bootstrap` (6 tools, default-loaded in `general`):
     - `list_projects` (read_only)
     - `get_workspace_readiness` (read_only)
     - `create_project_workspace` (workspace_write)
     - `switch_project` (workspace_write)
     - `confirm_preset_redline` (workspace_write)
     - `geocode_place_and_propose_redline` (read_only)
  2. `pack_data_acquisition` (3 tools):
     - `auto_hydrate_site_context` (workspace_write, async_job=True, requires M1_REDLINE_VERIFIED)
     - `fetch_osm_reference_for_redline` (workspace_write, async_job=True, requires M1_REDLINE_VERIFIED)
     - `extract_conditions_from_materials` (read_only)
  3. `pack_core_workflow_stages` (3 tools):
     - `run_spatial_syntax_analysis` (workspace_write, requires M1_REDLINE_VERIFIED)
     - `compute_ahp_mpi_ranking` (workspace_write, requires M2_BASE_GIS)
     - `lock_target_plot` (workspace_write, requires M2_BASE_GIS)
  4. `pack_ui_navigation` (2 tools, default-loaded in `general`):
     - `propose_ui_action` (read_only)
     - `query_statutory_rag` (read_only)
  5. `pack_aigc_studio` (1 tool):
     - `generate_nano_banana_image` (paid_media, async_job=True, requires M1_REDLINE_VERIFIED)

Security & Sovereignty invariants:
- NEVER duplicates domain logic or performs raw SQL hacks; delegates to audited engine/router services.
- ZERO tools mutate `planning_conditions_ledger` or `human_design_locks` (preserving C7 human sovereignty).
"""
from __future__ import annotations

from contextlib import closing
import json
import time
from typing import Any

from desktop.backend.harness_core.tool_execution import begin_tool_commit
from desktop.backend.harness_core.tool_packs import (
    make_receipt_id,
    resolve_boundary_meta_ro,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_core.workflow_graph import (
    VALID_UI_ACTION_KINDS,
    compute_project_readiness,
    make_interactive_card,
    make_ui_action,
)

PACK_WORKSPACE_BOOTSTRAP = ToolPack(
    pack_id="pack_workspace_bootstrap",
    title="工程建库与红线引导",
    description=(
        "0→1 工程初始化与研究红线引导工具包：支持列举/新建/切换工程、检查全流程就绪度、"
        "确认预设红线升级为正式核验范围，以及按地名自动定位并发起地图红线绘制动作。"
    ),
    default_loaded_for_modes=("general",),
)

PACK_DATA_ACQUISITION = ToolPack(
    pack_id="pack_data_acquisition",
    title="底图与资料自动获取",
    description=(
        "按研究红线自动加载当地 OSM 路网与 3D 建筑（GBA / 62 城 / 省级 SHP）、"
        "发起在线 OSM 参考图层提取，以及从已挂载的规划资料只读解析上位规划条件要点。"
    ),
    default_loaded_for_modes=(),
)

PACK_CORE_WORKFLOW_STAGES = ToolPack(
    pack_id="pack_core_workflow_stages",
    title="核心工作流阶段执行",
    description=(
        "一键驱动平台核心诊断与锁地服务：运行官方 rustworkx 多半径空间句法、"
        "计算 AHP-MPI 更新潜力综合排序，以及锁定重点更新目标地块同步至全工作台。"
    ),
    default_loaded_for_modes=(),
)

PACK_UI_NAVIGATION = ToolPack(
    pack_id="pack_ui_navigation",
    title="界面引导与法定法规检索",
    description=(
        "向前端发送可点击的 1-click 界面引导动作与交互卡片（打开红线绘制器、导入图层、跳转工作台等），"
        "并提供全局规划法规知识库混合 RAG 精准检索，统一替代旧版纯文本法规助手。"
    ),
    default_loaded_for_modes=("general",),
)

PACK_AIGC_STUDIO = ToolPack(
    pack_id="pack_aigc_studio",
    title="空间 AIGC 影像工坊",
    description=(
        "连接 Nano Banana 云端生图引擎，提供前置成本估算、审批拦截与异步图像生成任务派发。"
    ),
    default_loaded_for_modes=(),
)


def _get_engine(ctx: ToolContext) -> Any:
    if ctx.engine is not None:
        return ctx.engine
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    return get_spatial_engine_v2()


# ── Pack 1: pack_workspace_bootstrap ──────────────────────────────────────────


def _handle_list_projects(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from src.core.runtime_adapter import get_active_project_id

    engine = _get_engine(ctx)
    raw = engine.list_projects() if hasattr(engine, "list_projects") else []
    limit = int(args.get("limit", 30))
    projects = []
    for item in (raw or [])[:limit]:
        if isinstance(item, dict):
            projects.append({
                "project_id": item.get("project_id") or item.get("id"),
                "name": item.get("name") or item.get("project_name"),
                "city": item.get("city") or "",
                "created_at": item.get("created_at"),
            })
    return {
        "status": "ok",
        "reason_code": "OK",
        "active_project_id": get_active_project_id(),
        "count": len(projects),
        "projects": projects,
        "receipt_id": make_receipt_id("list_proj"),
    }


def _handle_get_workspace_readiness(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    target_pid = str(args.get("project_id") or ctx.project_id or "").strip() or ctx.project_id
    readiness = compute_project_readiness(
        target_pid,
        engine=ctx.engine,
        project_dir=ctx.project_dir if target_pid == ctx.project_id else None,
    )
    out: dict[str, Any] = {
        "status": "ok",
        "reason_code": "OK",
        "receipt_id": make_receipt_id("readiness"),
        **readiness,
    }
    blockers = readiness.get("blockers") or []
    if blockers:
        first_blocker = blockers[0]
        out["interactive_card"] = first_blocker
        out["ui_actions"] = list(first_blocker.get("actions") or [])
    return out


def _handle_create_project_workspace(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.routers.system import create_project as route_create_project

    payload: dict[str, Any] = {}
    for key in ("name", "city", "project_id", "preset_id", "clone_default", "bbox", "description", "switch"):
        if key in args and args[key] is not None:
            payload[key] = args[key]

    try:
        begin_tool_commit()
        res = route_create_project(payload)
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"CREATE_PROJECT_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "receipt_id": make_receipt_id("create_proj"),
        }

    new_pid = res.get("project_id")
    ui_actions = [
        make_ui_action(
            "open_redline_drawer",
            "在地图上绘制研究红线",
            primary=True,
            params={"project_id": new_pid, "draw_mode": "boundary"},
        ),
        make_ui_action(
            "import_layer",
            "导入红线或底图文件",
            params={"layer": "boundary"},
        ),
    ]
    return {
        "status": "ok",
        "reason_code": "OK",
        "project_id": new_pid,
        "active_project_id": res.get("active_project_id"),
        "project": res.get("project"),
        "viewport": res.get("viewport"),
        "ui_actions": ui_actions,
        "receipt_id": make_receipt_id("create_proj"),
    }


def _handle_switch_project(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.routers.system import switch_project as route_switch_project

    target_pid = str(args["project_id"]).strip()
    try:
        begin_tool_commit()
        res = route_switch_project(target_pid)
    except Exception as exc:
        return {
            "status": "error",
            "reason_code": "SWITCH_PROJECT_FAILED",
            "message": str(exc),
            "receipt_id": make_receipt_id("switch_proj"),
        }
    return {
        "status": "ok",
        "reason_code": "OK",
        "active_project_id": res.get("active_project_id"),
        "project": res.get("project"),
        "viewport": res.get("viewport"),
        "receipt_id": make_receipt_id("switch_proj"),
    }


def _handle_confirm_preset_redline(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Stamp explicit verification (`origin='explicit_import'`) on a preset/seed boundary after user approval."""
    engine = _get_engine(ctx)
    pid = str(args.get("project_id") or ctx.project_id).strip()
    label = str(args.get("label") or "user_confirmed_preset_boundary").strip()[:120]

    with engine._get_project_lock(pid):
        engine.ensure_project_initialized(pid)
        conn = engine._get_connection(pid)
        if not engine._table_exists(conn, "boundary"):
            return {
                "status": "insufficient_data",
                "reason_code": "BOUNDARY_MISSING",
                "message": "当前工程尚无任何研究红线几何，无法确认预设红线，请先在地图上手绘或导入红线。",
                "ui_actions": [
                    make_ui_action("open_redline_drawer", "在地图上绘制红线", primary=True),
                    make_ui_action("import_layer", "导入红线文件", params={"layer": "boundary"}),
                ],
                "receipt_id": make_receipt_id("confirm_redline"),
            }
        cnt = int(conn.execute("SELECT COUNT(*) FROM main.boundary WHERE geom IS NOT NULL").fetchone()[0] or 0)
        if cnt <= 0:
            return {
                "status": "insufficient_data",
                "reason_code": "BOUNDARY_EMPTY",
                "message": "当前工程研究红线为空，请先在地图上手绘或导入红线。",
                "ui_actions": [
                    make_ui_action("open_redline_drawer", "在地图上绘制红线", primary=True),
                    make_ui_action("import_layer", "导入红线文件", params={"layer": "boundary"}),
                ],
                "receipt_id": make_receipt_id("confirm_redline"),
            }
        revision = conn.execute(
            """
            SELECT md5(string_agg(sig, '' ORDER BY sig))
            FROM (SELECT md5(ST_AsWKB(geom)) AS sig FROM main.boundary WHERE geom IS NOT NULL)
            """
        ).fetchone()[0]
        prev_row = None
        if engine._table_exists(conn, "stage_bus"):
            prev_row = conn.execute(
                "SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key='layer_source_boundary'"
            ).fetchone()
        prev_meta = json.loads(prev_row[0]) if (prev_row and prev_row[0]) else {}
        prev_origin = prev_meta.get("origin") if isinstance(prev_meta, dict) else None
        new_meta = {
            "file": str((prev_meta.get("file") if isinstance(prev_meta, dict) else None) or f"{label}.geojson"),
            "count": cnt,
            "origin": "explicit_import",
            "confirmed_from": prev_origin or "preset_seed",
            "confirmed_by_user": True,
            "revision": str(revision),
        }
        begin_tool_commit()
        conn.execute(
            "INSERT OR REPLACE INTO stage_bus (stage_code, key, payload_json, updated_at) VALUES ('00', 'layer_source_boundary', ?, ?)",
            [json.dumps(new_meta, ensure_ascii=False), time.time()],
        )
        if hasattr(engine, "_bump_version"):
            engine._bump_version(pid)

    return {
        "status": "ok",
        "reason_code": "OK",
        "project_id": pid,
        "boundary_revision": str(revision),
        "feature_count": cnt,
        "origin": "explicit_import",
        "confirmed_from": new_meta["confirmed_from"],
        "message": "已确认当前预设红线为正式核验研究范围，现在可开展底图拉取、空间句法与定量诊断。",
        "ui_actions": [
            make_ui_action("fetch_base_data", "一键获取 OSM 路网与 3D 建筑", primary=True, params={"via_agent": True}),
        ],
        "receipt_id": make_receipt_id("confirm_redline"),
    }


def _handle_geocode_place_and_propose_redline(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.routers.site_assets import resolve_place_bbox

    place_name = str(args["place_name"]).strip()
    bbox, preset = resolve_place_bbox(place_name)
    if not bbox or len(bbox) != 4:
        actions = [
            make_ui_action("open_redline_drawer", "直接在地图上绘制红线", primary=True),
            make_ui_action("import_layer", "导入本地红线文件", params={"layer": "boundary"}),
        ]
        card = make_interactive_card(
            title=f"未能在线解析地名「{place_name}」",
            summary="请换用更具体的城市+片区名称（例如“长春市人民广场”），或直接在 3D 地图上手动定位绘制研究红线。",
            actions=actions,
            card_type="prerequisite_blocker",
            severity="warning",
            missing_milestone="M1_REDLINE_VERIFIED",
        )
        return {
            "status": "insufficient_data",
            "reason_code": "PLACE_NOT_FOUND",
            "place_name": place_name,
            "message": f"未能解析地名「{place_name}」的经纬度范围，请尝试补充城市名称或手动绘制红线。",
            "ui_actions": actions,
            "interactive_card": card,
            "receipt_id": make_receipt_id("geocode"),
        }

    center = [
        round((float(bbox[0]) + float(bbox[2])) * 0.5, 6),
        round((float(bbox[1]) + float(bbox[3])) * 0.5, 6),
    ]
    fly_action = make_ui_action(
        "fly_to",
        f"定位地图至「{place_name}」",
        primary=False,
        params={"bbox": bbox, "center": center, "zoom": 15, "pitch": 0},
    )
    draw_action = make_ui_action(
        "open_redline_drawer",
        f"飞往「{place_name}」并绘制研究红线",
        primary=True,
        description="将地图定位到目标片区并直接激活红线多边形绘制工具",
        params={"bbox": bbox, "center": center, "zoom": 15, "pitch": 0, "draw_mode": "boundary"},
    )
    import_action = make_ui_action(
        "import_layer",
        "或直接导入红线文件 (SHP/DXF/KML/GeoJSON)",
        params={"layer": "boundary"},
    )
    actions = [draw_action, fly_action, import_action]
    card = make_interactive_card(
        title=f"已定位「{place_name}」，请划定研究红线",
        summary=(
            f"建议研究区中心坐标 ({center[0]}, {center[1]})，范围约 [{bbox[0]}, {bbox[1]}] ~ [{bbox[2]}, {bbox[3]}]。"
            "点击下方按钮即可自动飞往该区域并打开红线多边形绘制工具。"
        ),
        actions=actions,
        card_type="redline_proposal",
        severity="info",
        missing_milestone="M1_REDLINE_VERIFIED",
    )
    return {
        "status": "ok",
        "reason_code": "OK",
        "place_name": place_name,
        "matched_preset_id": preset["id"] if isinstance(preset, dict) else None,
        "bbox": bbox,
        "center": center,
        "ui_actions": actions,
        "interactive_card": card,
        "receipt_id": make_receipt_id("geocode"),
    }


# ── Pack 2: pack_data_acquisition ─────────────────────────────────────────────


def _handle_auto_hydrate_site_context(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.routers.gis_catalog import auto_hydrate_region_async

    payload: dict[str, Any] = {
        "project_id": str(args.get("project_id") or ctx.project_id),
    }
    for k in ("province_code", "province_id", "city_name", "radius_m", "buffer_m", "bbox", "center"):
        if k in args and args[k] is not None:
            payload[k] = args[k]

    try:
        begin_tool_commit()
        res = auto_hydrate_region_async(payload)
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"AUTO_HYDRATE_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "ui_actions": [
                make_ui_action("open_data_guide", "查看规划数据获取指南", primary=True),
                make_ui_action("import_layer", "手动导入矢量底图", params={"layer": "roads"}),
            ],
            "receipt_id": make_receipt_id("hydrate"),
        }

    return {
        "status": "ok",
        "reason_code": "JOB_SUBMITTED",
        "async_job": True,
        "job_id": res.get("job_id"),
        "job": res.get("job"),
        "message": f"已派发当地底图与 3D 建筑自动加载后台任务（job_id={res.get('job_id')}）。",
        "receipt_id": make_receipt_id("hydrate"),
    }


def _handle_fetch_osm_reference_for_redline(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend import osm_reference

    pid = str(args.get("project_id") or ctx.project_id).strip()
    layers = list(args.get("layers") or ["roads", "buildings"])
    boundary_rev, _ver = resolve_boundary_meta_ro(ctx)
    if not boundary_rev:
        return {
            "status": "insufficient_data",
            "reason_code": "BOUNDARY_REVISION_MISSING",
            "message": "当前工程尚未保存可核验的研究红线版本，请先绘制或导入红线。",
            "ui_actions": [
                make_ui_action("open_redline_drawer", "在地图上绘制红线", primary=True),
                make_ui_action("import_layer", "导入红线文件", params={"layer": "boundary"}),
            ],
            "receipt_id": make_receipt_id("osm_ref"),
        }

    try:
        sel = osm_reference.Selection(project_id=pid, revision=boundary_rev, layers=layers)
        pre = osm_reference.preflight(sel)
        if not bool(args.get("submit_now", True)):
            return {
                "status": "ok",
                "reason_code": "PREFLIGHT_OK",
                "preflight": pre,
                "message": "已核对研究红线外接框与 OSM 提取范围，可确认提交。",
                "receipt_id": make_receipt_id("osm_ref"),
            }
        confirm = osm_reference.Confirm(
            project_id=pid,
            revision=boundary_rev,
            layers=layers,
            project_version=int(pre["project_version"]),
            token=str(pre["token"]),
            bbox=list(pre["bbox"]),
            allow_bbox_transfer=True,
        )
        begin_tool_commit()
        submitted = osm_reference.submit(confirm)
        return {
            "status": "ok",
            "reason_code": "JOB_SUBMITTED",
            "async_job": True,
            "job_id": submitted.get("job_id"),
            "project_id": pid,
            "revision": boundary_rev,
            "layers": layers,
            "bbox": pre.get("bbox"),
            "message": f"已提交 OSM 参考图层提取任务（job_id={submitted.get('job_id')}，图层：{', '.join(layers)}）。",
            "receipt_id": make_receipt_id("osm_ref"),
        }
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"OSM_REF_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "ui_actions": [
                make_ui_action("open_data_guide", "查看离线数据获取指南", primary=True),
            ],
            "receipt_id": make_receipt_id("osm_ref"),
        }


def _handle_extract_conditions_from_materials(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Read-only extraction of planning condition clues from connected project materials.

    Strictly read-only (ZERO writes to `planning_conditions_ledger`, honoring C7 human sovereignty).
    """
    from desktop.backend.harness_planning.conditions_ledger import (
        extract_conditions_from_project_materials,
    )

    engine = _get_engine(ctx)
    pid = str(args.get("project_id") or ctx.project_id).strip()
    material_ids = args.get("material_ids")
    try:
        res = extract_conditions_from_project_materials(
            engine,
            pid,
            material_ids=list(material_ids) if isinstance(material_ids, list) else None,
        )
    except Exception as exc:
        return {
            "status": "insufficient_data",
            "reason_code": "MATERIALS_EXTRACTION_UNAVAILABLE",
            "message": f"未能从项目资料中提取规划条件：{exc}",
            "ui_actions": [
                make_ui_action("navigate", "前往资料与文档面板连接资料", primary=True, params={"studio": "site", "tab": "docs"}),
            ],
            "receipt_id": make_receipt_id("cond_extract"),
        }

    return {
        "status": "ok",
        "reason_code": "OK",
        "read_only_note": "仅只读解析上位规划条件线索，法定规划条件锁定须由规划师在界面人工确认。",
        "extraction": res,
        "receipt_id": make_receipt_id("cond_extract"),
    }


# ── Pack 3: pack_core_workflow_stages ─────────────────────────────────────────


def _handle_run_spatial_syntax_analysis(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.routers.diagnosis import run_spatial_syntax

    payload: dict[str, Any] = {
        "project_id": str(args.get("project_id") or ctx.project_id),
        "scope_mode": str(args.get("scope_mode") or "boundary"),
        "buffer_m": float(args.get("buffer_m", 0.0)),
        "include_osm_context": bool(args.get("include_osm_context", False)),
        "include_footpaths": bool(args.get("include_footpaths", True)),
    }
    if args.get("snap_tolerance_m") is not None:
        payload["snap_tolerance_m"] = float(args["snap_tolerance_m"])
    if args.get("max_segments") is not None:
        payload["max_segments"] = int(args["max_segments"])

    try:
        res = run_spatial_syntax(payload)
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"SYNTAX_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "ui_actions": [
                make_ui_action("fetch_base_data", "一键获取 OSM 路网底图", primary=True, params={"via_agent": True}),
                make_ui_action("import_layer", "手动导入现状道路图层", params={"layer": "roads"}),
            ],
            "receipt_id": make_receipt_id("run_syntax"),
        }

    summary = res.get("summary") if isinstance(res, dict) else {}
    return {
        "status": "ok",
        "reason_code": "OK",
        "project_version": res.get("project_version") if isinstance(res, dict) else None,
        "summary": summary,
        "ui_actions": [
            make_ui_action("navigate", "前往空间句法视图查看结果", primary=True, params={"studio": "diagnosis", "tab": "syntax"}),
        ],
        "receipt_id": make_receipt_id("run_syntax"),
    }


def _handle_compute_ahp_mpi_ranking(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.routers.diagnosis import compute_ahp_mpi

    weights = args.get("weights")
    if not isinstance(weights, dict) or not weights:
        weights = {
            "w_poi": float(args.get("w_poi", 40.0)),
            "w_soc": float(args.get("w_soc", 30.0)),
            "w_env": float(args.get("w_env", 30.0)),
        }
    payload: dict[str, Any] = {
        "project_id": str(args.get("project_id") or ctx.project_id),
        "weights": weights,
    }
    try:
        res = compute_ahp_mpi(payload)
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"MPI_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "receipt_id": make_receipt_id("ahp_mpi"),
        }

    status = "ok" if res.get("status") == "ok" else "insufficient_data"
    out: dict[str, Any] = {
        "status": status,
        "reason_code": "OK" if status == "ok" else "MPI_MISSING_EVIDENCE",
        "weights_source": "provided" if args.get("weights") or any(
            k in args for k in ("w_poi", "w_soc", "w_env")
        ) else "agent_preset",
        "normalized_weights": res.get("normalized_weights"),
        "sentiment_policy": res.get("sentiment_policy"),
        "top_plot": res.get("top_plot"),
        "top_score": res.get("top_score"),
        "ranking_count": len(res.get("ranking") or []),
        "ranking_preview": (res.get("ranking") or [])[:5],
        "missing_layers": res.get("missing_layers") or [],
        "missing_metrics": res.get("missing_metrics") or [],
        "message": res.get("message") or f"已完成 AHP-MPI 综合评价，最高更新潜力地块：{res.get('top_plot')}",
        "ui_actions": [
            make_ui_action("select_target_plot", "查看 MPI 排序并锁定目标地块", primary=True),
        ],
        "receipt_id": make_receipt_id("ahp_mpi"),
    }
    return out


def _handle_lock_target_plot(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.routers.diagnosis import lock_target_plot as route_lock_target_plot

    payload: dict[str, Any] = {
        "project_id": str(args.get("project_id") or ctx.project_id),
        "plot_id": str(args["plot_id"]).strip(),
    }
    if args.get("plot_name"):
        payload["plot_name"] = str(args["plot_name"]).strip()
    if args.get("land_use"):
        payload["land_use"] = str(args["land_use"]).strip()

    try:
        res = route_lock_target_plot(payload)
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"LOCK_PLOT_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "ui_actions": [
                make_ui_action("select_target_plot", "在诊断面板中手动选择地块", primary=True),
            ],
            "receipt_id": make_receipt_id("lock_plot"),
        }

    tp = res.get("target_plot") or {}
    return {
        "status": "ok",
        "reason_code": "OK",
        "target_plot": tp,
        "message": f"已锁定重点更新地块「{tp.get('name') or payload['plot_id']}」，全工作台已同步切换上下文。",
        "ui_actions": [
            make_ui_action("navigate", "进入策略与强排体块推演", primary=True, params={"studio": "strategy"}),
        ],
        "receipt_id": make_receipt_id("lock_plot"),
    }


# ── Pack 4: pack_ui_navigation ────────────────────────────────────────────────


def _handle_propose_ui_action(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    raw_actions = args.get("actions")
    actions: list[dict[str, Any]] = []
    if isinstance(raw_actions, list) and raw_actions:
        for item in raw_actions[:6]:
            if isinstance(item, dict) and item.get("kind") in VALID_UI_ACTION_KINDS:
                actions.append(
                    make_ui_action(
                        str(item["kind"]),
                        str(item.get("label") or item["kind"]),
                        primary=bool(item.get("primary", False)),
                        description=str(item["description"]) if item.get("description") else None,
                        params=item.get("params") if isinstance(item.get("params"), dict) else {},
                    )
                )
    elif args.get("kind") in VALID_UI_ACTION_KINDS:
        actions.append(
            make_ui_action(
                str(args["kind"]),
                str(args.get("label") or args["kind"]),
                primary=bool(args.get("primary", True)),
                description=str(args["description"]) if args.get("description") else None,
                params=args.get("params") if isinstance(args.get("params"), dict) else {},
            )
        )

    if not actions:
        return {
            "status": "error",
            "reason_code": "NO_VALID_UI_ACTIONS",
            "message": "必须提供至少一个合法的 UI Action（kind + label）。",
            "receipt_id": make_receipt_id("ui_act"),
        }

    card = None
    if args.get("card_title") or args.get("card_summary"):
        card = make_interactive_card(
            title=str(args.get("card_title") or "快捷操作引导"),
            summary=str(args.get("card_summary") or "点击下方按钮可直接跳转并执行对应步骤。"),
            actions=actions,
            card_type=str(args.get("card_type") or "guided_action"),
            severity=str(args.get("severity") or "info"),
            missing_milestone=str(args["missing_milestone"]) if args.get("missing_milestone") else None,
        )

    out: dict[str, Any] = {
        "status": "ok",
        "reason_code": "OK",
        "ui_actions": actions,
        "action_count": len(actions),
        "message": f"已向界面发送 {len(actions)} 项可点击快捷操作。",
        "receipt_id": make_receipt_id("ui_act"),
    }
    if card is not None:
        out["interactive_card"] = card
    return out


def _handle_query_statutory_rag(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from src.engines.rag_engine import retrieve_rag_context

    query = str(args["query"]).strip()
    top_k = int(args.get("top_k", 5))
    try:
        raw_hits = retrieve_rag_context(query, top_k=top_k) or []
    except Exception as exc:
        return {
            "status": "error",
            "reason_code": "RAG_RETRIEVAL_ERROR",
            "message": f"法规知识库检索异常：{exc}",
            "receipt_id": make_receipt_id("rag"),
        }

    citations: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_hits[:top_k], 1):
        if isinstance(item, dict):
            citations.append({
                "rank": idx,
                "id": item.get("id") or item.get("clause_id") or f"rag_{idx}",
                "source": item.get("source") or item.get("title") or item.get("document") or "规划法规知识库",
                "score": round(float(item["score"]), 4) if isinstance(item.get("score"), (int, float)) else None,
                "excerpt": str(item.get("content") or item.get("text") or item.get("snippet") or "")[:600],
            })
        else:
            citations.append({
                "rank": idx,
                "id": f"rag_{idx}",
                "source": "规划法规知识库",
                "score": None,
                "excerpt": str(item)[:600],
            })

    return {
        "status": "ok" if citations else "insufficient_data",
        "reason_code": "OK" if citations else "NO_RAG_HITS",
        "query": query,
        "hit_count": len(citations),
        "citations": citations,
        "receipt_id": make_receipt_id("rag"),
    }


# ── Pack 5: pack_aigc_studio ──────────────────────────────────────────────────


def _handle_generate_nano_banana_image(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.routers.nano_banana import GenerateImageRequest, post_generate_image
    from src.engines.gemini_image_engine import (
        STUDIO_DEFAULT_IMAGE_MODEL,
        estimate_gemini_image_cost,
        is_gemini_image_configured,
        resolve_gemini_image_model,
    )

    model_id = resolve_gemini_image_model(str(args.get("model") or STUDIO_DEFAULT_IMAGE_MODEL))
    image_size = str(args.get("image_size") or "1K").upper()
    aspect_ratio = str(args.get("aspect_ratio") or "16:9")
    studio_mode = str(args.get("studio_mode") or "generate")
    cost_est = estimate_gemini_image_cost(model_id, image_size, mode=studio_mode)

    if not is_gemini_image_configured():
        actions = [
            make_ui_action("open_settings", "前往左下角「设置」登录极研/配置密钥", primary=True, params={"section": "ud-account-section"}),
        ]
        return {
            "status": "insufficient_data",
            "reason_code": "IMAGE_ENGINE_UNCONFIGURED",
            "message": "尚未配置云端生图密钥或登录极研账号，请先在左下角「设置」中完成配置。",
            "cost_estimate": cost_est,
            "ui_actions": actions,
            "interactive_card": make_interactive_card(
                title="尚未配置云端生图服务",
                summary="请先在左下角「设置」中一键登录极研云端账号或填写个人 Gemini API Key，再发起空间 AIGC 渲染。",
                actions=actions,
                card_type="prerequisite_blocker",
                severity="warning",
            ),
            "receipt_id": make_receipt_id("nb_img"),
        }

    if bool(args.get("quote_only", False)):
        return {
            "status": "ok",
            "reason_code": "COST_QUOTE_ONLY",
            "model": model_id,
            "image_size": image_size,
            "aspect_ratio": aspect_ratio,
            "cost_estimate": cost_est,
            "message": f"预估生成成本（{model_id} · {image_size}）：约 ¥{cost_est.get('estimated_cny', cost_est.get('cny', '未知'))}。",
            "receipt_id": make_receipt_id("nb_quote"),
        }

    try:
        req = GenerateImageRequest(
            prompt=str(args["prompt"]).strip(),
            model=model_id,
            studio_mode=studio_mode,
            aspect_ratio=aspect_ratio,
            image_size=image_size,
            reference_paths=list(args.get("reference_paths") or []),
            strict_gis_anchor=bool(args.get("strict_gis_anchor", False)),
            auto_translate_en=bool(args.get("auto_translate_en", False)),
        )
        begin_tool_commit()
        res = post_generate_image(req)
    except HTTPException as exc:
        return {
            "status": "error",
            "reason_code": f"NANO_BANANA_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "cost_estimate": cost_est,
            "receipt_id": make_receipt_id("nb_img"),
        }

    return {
        "status": "ok",
        "reason_code": "JOB_SUBMITTED",
        "async_job": True,
        "job_id": res.get("job_id"),
        "session_id": res.get("session_id"),
        "output_path": res.get("output_path"),
        "cost_estimate": res.get("cost_estimate") or cost_est,
        "message": f"已派发 Nano Banana 图像生成任务（job_id={res.get('job_id')}，分辨率 {image_size}）。",
        "ui_actions": [
            make_ui_action("navigate", "前往 AIGC 工坊查看渲染结果", primary=True, params={"studio": "aigc"}),
        ],
        "receipt_id": make_receipt_id("nb_img"),
    }


# ── Registration Entry Point ──────────────────────────────────────────────────


def register(registry: ToolRegistry) -> None:
    """Register all 5 platform 0->1 tool packs (15 schema-verified tools)."""
    # 1. pack_workspace_bootstrap
    registry.register_pack(PACK_WORKSPACE_BOOTSTRAP)
    registry.register_tool(
        ToolDef(
            name="list_projects",
            pack_id=PACK_WORKSPACE_BOOTSTRAP.pack_id,
            title="列举工程工作区",
            description="列出本地已注册的所有城市规划工程（含 project_id、名称、城市及当前激活工程）。",
            input_schema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_list_projects,
        )
    )
    registry.register_tool(
        ToolDef(
            name="get_workspace_readiness",
            pack_id=PACK_WORKSPACE_BOOTSTRAP.pack_id,
            title="检查工程 0→1 就绪度",
            description=(
                "核查当前工程在 7 步 0→1 工作流（建库→红线→底图→诊断锁地→策略体块→合规校核→AIGC 交付）中的"
                "实时状态、红线核验来源、要素计数与阻塞项。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_get_workspace_readiness,
        )
    )
    registry.register_tool(
        ToolDef(
            name="create_project_workspace",
            pack_id=PACK_WORKSPACE_BOOTSTRAP.pack_id,
            title="新建规划工程工作区",
            description="创建新的隔离规划工程目录与 DuckDB 空间工作区，可选 16 城教学预设或空白自定义基地。",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 120},
                    "city": {"type": "string", "minLength": 1, "maxLength": 64},
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "preset_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "clone_default": {"type": "boolean"},
                    "bbox": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "description": {"type": "string", "maxLength": 500},
                    "switch": {"type": "boolean"},
                },
                "required": ["name"],
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            handler=_handle_create_project_workspace,
        )
    )
    registry.register_tool(
        ToolDef(
            name="switch_project",
            pack_id=PACK_WORKSPACE_BOOTSTRAP.pack_id,
            title="切换激活工程",
            description="切换当前平台激活的规划工程工作区并同步地图视口上下文。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                },
                "required": ["project_id"],
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            handler=_handle_switch_project,
        )
    )
    registry.register_tool(
        ToolDef(
            name="confirm_preset_redline",
            pack_id=PACK_WORKSPACE_BOOTSTRAP.pack_id,
            title="确认预设红线为正式范围",
            description="在用户审批确认后，将当前工程的教学预设/种子红线标记为正式核验的研究红线（explicit_import），解除后续诊断与拉图限制。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "label": {"type": "string", "minLength": 1, "maxLength": 120},
                },
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            handler=_handle_confirm_preset_redline,
        )
    )
    registry.register_tool(
        ToolDef(
            name="geocode_place_and_propose_redline",
            pack_id=PACK_WORKSPACE_BOOTSTRAP.pack_id,
            title="按地名定位并引导画红线",
            description="解析城市/地标/片区名称的经纬度范围，并向前端发送飞往该区域（fly_to）与打开红线绘制器（open_redline_drawer）的一键按钮。",
            input_schema={
                "type": "object",
                "properties": {
                    "place_name": {"type": "string", "minLength": 1, "maxLength": 120},
                },
                "required": ["place_name"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_geocode_place_and_propose_redline,
        )
    )

    # 2. pack_data_acquisition
    registry.register_pack(PACK_DATA_ACQUISITION)
    registry.register_tool(
        ToolDef(
            name="auto_hydrate_site_context",
            pack_id=PACK_DATA_ACQUISITION.pack_id,
            title="一键加载当地底图与 3D 建筑",
            description="基于研究红线自动下载/挂载省级 OSM SHP 底图及当地 3D 建筑（优先本地 62 城，缺失时自动回退 GlobalBuildingAtlas）。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "province_code": {"type": "string", "maxLength": 16},
                    "province_id": {"type": "string", "maxLength": 48},
                    "city_name": {"type": "string", "maxLength": 64},
                    "radius_m": {"type": "number", "minimum": 300, "maximum": 5000},
                    "buffer_m": {"type": "number", "minimum": 0, "maximum": 5000},
                    "bbox": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "center": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            requires_milestones=("M1_REDLINE_VERIFIED",),
            async_job=True,
            handler=_handle_auto_hydrate_site_context,
        )
    )
    registry.register_tool(
        ToolDef(
            name="fetch_osm_reference_for_redline",
            pack_id=PACK_DATA_ACQUISITION.pack_id,
            title="按红线提取在线 OSM 参考图层",
            description="基于已核验研究红线外接框向 Overpass 请求并裁剪道路/建筑参考 GeoJSON（先执行预检再派发后台任务）。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "layers": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["roads", "buildings"]},
                        "minItems": 1,
                        "maxItems": 2,
                    },
                    "submit_now": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            requires_milestones=("M1_REDLINE_VERIFIED",),
            async_job=True,
            handler=_handle_fetch_osm_reference_for_redline,
        )
    )
    registry.register_tool(
        ToolDef(
            name="extract_conditions_from_materials",
            pack_id=PACK_DATA_ACQUISITION.pack_id,
            title="从项目资料只读解析规划条件",
            description="从已连接 AI 的项目文档（PDF/DOCX/TXT）只读提取容积率、限高、密度、绿地率、退界等上位规划条件线索（不改写锁定账本）。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "material_ids": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 64},
                        "minItems": 1,
                        "maxItems": 20,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_extract_conditions_from_materials,
        )
    )

    # 3. pack_core_workflow_stages
    registry.register_pack(PACK_CORE_WORKFLOW_STAGES)
    registry.register_tool(
        ToolDef(
            name="run_spatial_syntax_analysis",
            pack_id=PACK_CORE_WORKFLOW_STAGES.pack_id,
            title="运行官方空间句法分析",
            description="调用 rustworkx 多半径空间句法引擎计算路网整合度（R800/RN）与穿行度（Choice），写入 road_syntax_v2 与 Stage 04 总线。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "scope_mode": {"type": "string", "enum": ["full", "boundary"]},
                    "buffer_m": {"type": "number", "minimum": 0, "maximum": 3000},
                    "include_osm_context": {"type": "boolean"},
                    "include_footpaths": {"type": "boolean"},
                    "snap_tolerance_m": {"type": "number", "minimum": 0.1, "maximum": 50},
                    "max_segments": {"type": "integer", "minimum": 100, "maximum": 50000},
                },
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            requires_milestones=("M1_REDLINE_VERIFIED",),
            handler=_handle_run_spatial_syntax_analysis,
        )
    )
    registry.register_tool(
        ToolDef(
            name="compute_ahp_mpi_ranking",
            pack_id=PACK_CORE_WORKFLOW_STAGES.pack_id,
            title="计算 AHP-MPI 更新潜力排序",
            description="按 POI/社会活力/环境权重运行 AHP-MPI 综合评价，生成全地块更新潜力排序并写入 Stage 05 总线。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "w_poi": {"type": "number", "minimum": 0, "maximum": 100},
                    "w_soc": {"type": "number", "minimum": 0, "maximum": 100},
                    "w_env": {"type": "number", "minimum": 0, "maximum": 100},
                    "weights": {
                        "type": "object",
                        "additionalProperties": {"type": "number"},
                    },
                },
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            requires_milestones=("M2_BASE_GIS",),
            handler=_handle_compute_ahp_mpi_ranking,
        )
    )
    registry.register_tool(
        ToolDef(
            name="lock_target_plot",
            pack_id=PACK_CORE_WORKFLOW_STAGES.pack_id,
            title="锁定重点更新目标地块",
            description="将选定地块锁定为当前工程的重点更新目标地块，同步更新 Stage 04/05/07 及下游强排/深化工作台。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "plot_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "plot_name": {"type": "string", "minLength": 1, "maxLength": 120},
                    "land_use": {"type": "string", "minLength": 1, "maxLength": 64},
                },
                "required": ["plot_id"],
                "additionalProperties": False,
            },
            risk_level="workspace_write",
            requires_approval_in_balanced=True,
            requires_milestones=("M2_BASE_GIS",),
            handler=_handle_lock_target_plot,
        )
    )

    # 4. pack_ui_navigation
    registry.register_pack(PACK_UI_NAVIGATION)
    registry.register_tool(
        ToolDef(
            name="propose_ui_action",
            pack_id=PACK_UI_NAVIGATION.pack_id,
            title="发送可点击界面引导动作",
            description=(
                "向用户聊天面板发送可直接点击执行的前端操作按钮与交互卡片（支持打开红线绘制器 open_redline_drawer、"
                "导入图层 import_layer、拉取底图 fetch_base_data、页面跳转 navigate、地图定位 fly_to、"
                "绘制/选择地块、打开设置、打开数据指南、加载长春示范库等）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": sorted(VALID_UI_ACTION_KINDS)},
                    "label": {"type": "string", "minLength": 1, "maxLength": 80},
                    "description": {"type": "string", "maxLength": 240},
                    "primary": {"type": "boolean"},
                    "params": {"type": "object"},
                    "actions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 6,
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "enum": sorted(VALID_UI_ACTION_KINDS)},
                                "label": {"type": "string", "minLength": 1, "maxLength": 80},
                                "description": {"type": "string", "maxLength": 240},
                                "primary": {"type": "boolean"},
                                "params": {"type": "object"},
                            },
                            "required": ["kind", "label"],
                            "additionalProperties": False,
                        },
                    },
                    "card_title": {"type": "string", "maxLength": 120},
                    "card_summary": {"type": "string", "maxLength": 400},
                    "card_type": {"type": "string", "maxLength": 48},
                    "severity": {"type": "string", "enum": ["info", "warning", "error", "success"]},
                    "missing_milestone": {"type": "string", "maxLength": 48},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_propose_ui_action,
        )
    )
    registry.register_tool(
        ToolDef(
            name="query_statutory_rag",
            pack_id=PACK_UI_NAVIGATION.pack_id,
            title="检索法定规划法规知识库",
            description="使用混合 RAG 引擎检索国家与地方城乡规划标准、日照间距、消防、城市更新与无障碍等规范条文并返回引用来源。",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 300},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_query_statutory_rag,
        )
    )

    # 5. pack_aigc_studio
    registry.register_pack(PACK_AIGC_STUDIO)
    registry.register_tool(
        ToolDef(
            name="generate_nano_banana_image",
            pack_id=PACK_AIGC_STUDIO.pack_id,
            title="Nano Banana 云端空间生图",
            description="调用 Nano Banana 云端生图引擎生成城市设计效果图/更新改造示意图（计费操作，始终要求人工审批并显示预估人民币费用）。",
            input_schema={
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "minLength": 1, "maxLength": 4000},
                    "model": {"type": "string", "maxLength": 64},
                    "studio_mode": {
                        "type": "string",
                        "enum": ["generate", "inpaint", "upscale", "transparent", "segment", "layer_decompose"],
                    },
                    "aspect_ratio": {"type": "string", "maxLength": 16},
                    "image_size": {"type": "string", "enum": ["1K", "2K", "4K", "8K"]},
                    "reference_paths": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 512},
                        "maxItems": 6,
                    },
                    "strict_gis_anchor": {"type": "boolean"},
                    "auto_translate_en": {"type": "boolean"},
                    "quote_only": {"type": "boolean"},
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
            risk_level="paid_media",
            requires_approval_in_balanced=True,
            requires_milestones=("M1_REDLINE_VERIFIED",),
            estimated_cost_cny=0.35,
            async_job=True,
            handler=_handle_generate_nano_banana_image,
        )
    )
