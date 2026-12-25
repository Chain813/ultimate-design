"""L5-B Extension Pack (`pack_modeling_dcc`, 10 Schema-Verified Tools).

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.

10 Tools:
1. `build_scene_ir_from_project` (`read_only`)
2. `edit_scene_ir_semantic` (`proposal_write`)
3. `raytrace_scene_3d_physics` (`read_only`)
4. `audit_imported_cad_dxf` (`read_only`)
5. `export_cad_dxf_bundle` (`proposal_write`)
6. `export_sketchup_bundle` (`proposal_write`)
7. `export_blender_bundle` (`proposal_write`)
8. `inspect_dcc_bridges` (`read_only`)
9. `sync_live_dcc_scene` (`external_write` — ALWAYS requires human approval even in `auto_sandbox`)
10. `capture_dcc_viewport` (`read_only` — vision-ready PNG compatible with L5-A `agent_loop.py`)
"""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from uuid import uuid4

from desktop.backend.harness_core.tool_packs import ensure_export_dir, make_receipt_id
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)

PACK_MODELING_DCC = ToolPack(
    pack_id="pack_modeling_dcc",
    title="三维场景 IR 与 CAD/SketchUp/Blender 建模联动",
    description=(
        "构建 CityJSON 2.0 统一三维场景 IR、参数化语义编辑、真 3D 光线追踪物理求解（日照/SVF/视廊）、"
        "国标双向 CAD DXF 读写校核、SketchUp (.dae+.obj+.rb) / Blender (.glb+bpy) 离线导出与本机回环实时桥接。"
    ),
    default_loaded_for_modes=(),
)


def _resolve_scene_for_tool(ctx: ToolContext, scene_id: str | None) -> tuple[dict[str, Any] | None, str | None]:
    """Load requested scene from `SceneIRStore`, falling back to latest cached/stored scene or building on-the-fly."""
    from desktop.backend.harness_modeling.scene_ir import (
        SceneIRStore,
        build_scene_ir_from_project,
    )

    store = SceneIRStore(ctx.project_dir, ctx.project_id)
    target_id = str(scene_id or ctx.extra.get("last_scene_id") or "").strip()
    if target_id:
        loaded = store.get_scene(target_id)
        if loaded is not None:
            return loaded, None
        if scene_id:
            return None, "SCENE_NOT_FOUND"

    recent = store.list_scenes(limit=1)
    if recent:
        loaded = store.get_scene(str(recent[0]["scene_id"]))
        if loaded is not None:
            ctx.extra["last_scene_id"] = str(loaded.get("scene_id") or "")
            return loaded, None

    # Build a fresh read-only Scene IR from current workspace/proposals if none exists yet
    built = build_scene_ir_from_project(
        ctx.engine,
        ctx.project_dir,
        ctx.project_id,
        variant="A",
        include_existing_buildings=True,
    )
    store.save_scene(built)
    ctx.extra["last_scene_id"] = str(built.get("scene_id") or "")
    return built, None


def _compact_scene_summary(scene: dict[str, Any]) -> dict[str, Any]:
    meta = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}
    return {
        "scene_id": str(scene.get("scene_id") or ""),
        "project_id": str(scene.get("project_id") or ""),
        "title": str(scene.get("title") or ""),
        "variant": str(scene.get("variant") or "A"),
        "scene_revision": int(scene.get("scene_revision") or 1),
        "crs_epsg": str(meta.get("crs_epsg") or scene.get("crs_epsg") or ""),
        "local_origin_m": meta.get("local_origin_m"),
        "building_count": len(scene.get("buildings") or []),
        "parcel_count": len(scene.get("parcels") or []),
        "road_count": len(scene.get("roads") or []),
        "metrics": scene.get("metrics") or {},
        "building_ids": [
            str(b.get("building_id") or b.get("stable_uid") or "")
            for b in (scene.get("buildings") or [])[:40]
            if isinstance(b, dict)
        ],
    }


def _handle_build_scene_ir(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import (
        SceneIRStore,
        build_scene_ir_from_project,
        scene_ir_to_wgs84_overlay,
    )

    scene = build_scene_ir_from_project(
        ctx.engine,
        ctx.project_dir,
        ctx.project_id,
        variant=str(args.get("variant") or "A"),
        include_existing_buildings=bool(args.get("include_existing_buildings", True)),
        massing_study_id=args.get("massing_study_id"),
        title=args.get("title"),
        crs_mode=str(args.get("crs_mode") or "cgcs2000_3deg"),
    )
    if bool(args.get("persist", True)):
        SceneIRStore(ctx.project_dir, ctx.project_id).save_scene(scene)
    ctx.extra["last_scene_id"] = str(scene.get("scene_id") or "")
    overlay = scene_ir_to_wgs84_overlay(scene)
    has_geom = bool(scene.get("buildings") or scene.get("parcels") or scene.get("site_boundary"))
    return {
        "status": "ok" if has_geom else "insufficient_data",
        "reason_code": "OK" if has_geom else "EMPTY_SCENE_GEOMETRY",
        **_compact_scene_summary(scene),
        "overlay_geojson": overlay,
        "receipt_id": make_receipt_id("scene_ir"),
    }


def _handle_edit_scene_ir_semantic(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import (
        SceneIRError,
        SceneIRStore,
        apply_semantic_edit,
        scene_ir_to_wgs84_overlay,
    )

    scene, err = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    if scene is None:
        return {
            "status": "error",
            "reason_code": err or "SCENE_NOT_FOUND",
            "message": "未找到指定的三维场景 IR 快照。",
            "receipt_id": make_receipt_id("scene_edit"),
        }

    ops = list(args.get("operations") or [])
    try:
        updated = apply_semantic_edit(scene, ops, origin="ai")
    except (SceneIRError, ValueError) as exc:
        return {
            "status": "error",
            "reason_code": getattr(exc, "code", "INVALID_SEMANTIC_EDIT"),
            "message": str(exc)[:300],
            "receipt_id": make_receipt_id("scene_edit"),
        }

    if bool(args.get("persist", True)):
        SceneIRStore(ctx.project_dir, ctx.project_id).save_scene(updated)
    ctx.extra["last_scene_id"] = str(updated.get("scene_id") or "")
    overlay = scene_ir_to_wgs84_overlay(updated)
    return {
        "status": "ok",
        "reason_code": "OK",
        "applied_operation_count": len(ops),
        **_compact_scene_summary(updated),
        "overlay_geojson": overlay,
        "receipt_id": make_receipt_id("scene_edit"),
    }


def _handle_raytrace_scene_3d(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.mesh_3d import raytrace_scene_3d

    scene, err = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    if scene is None:
        return {
            "status": "insufficient_data",
            "reason_code": err or "SCENE_NOT_FOUND",
            "message": "缺少可进行真 3D 光线追踪的场景模型。",
            "receipt_id": make_receipt_id("ray3d"),
        }

    try:
        res = raytrace_scene_3d(
            scene,
            standard_day=str(args.get("standard_day") or "dahan"),
            step_minutes=int(args.get("step_minutes", 15)),
            required_hours=args.get("required_hours"),
            svf_grid_step_m=float(args.get("svf_grid_step_m", 20.0)),
            view_corridor=args.get("view_corridor"),
        )
    except ValueError as exc:
        return {
            "status": "error",
            "reason_code": str(exc)[:64] or "INVALID_RAYTRACE_ARGUMENT",
            "message": str(exc)[:300],
            "receipt_id": make_receipt_id("ray3d"),
        }
    except RuntimeError as exc:
        if str(exc) == "TRIMESH_UNAVAILABLE":
            return {
                "status": "insufficient_data",
                "reason_code": "TRIMESH_UNAVAILABLE",
                "message": "当前运行环境未安装 trimesh，无法执行真 3D 网格光线追踪。",
                "receipt_id": make_receipt_id("ray3d"),
            }
        raise
    out = dict(res)
    out["scene_id"] = str(scene.get("scene_id") or "")
    out.setdefault("receipt_id", make_receipt_id("ray3d"))
    return out


def _handle_audit_imported_cad_dxf(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.cad_dxf import import_and_audit_dxf

    raw_bytes: bytes | None = None
    filename = str(args.get("filename") or "upload.dxf")

    if args.get("dxf_base64"):
        try:
            raw_bytes = base64.b64decode(str(args["dxf_base64"]))
        except Exception:
            return {
                "status": "error",
                "reason_code": "INVALID_DXF_BASE64",
                "message": "dxf_base64 解码失败。",
                "receipt_id": make_receipt_id("cad_audit"),
            }
    elif args.get("dxf_text") is not None:
        raw_bytes = str(args["dxf_text"]).encode("utf-8")
    elif args.get("file_path"):
        cand = Path(str(args["file_path"])).resolve()
        root = Path(ctx.project_dir).resolve()
        if root != cand and root not in cand.parents:
            return {
                "status": "blocked",
                "reason_code": "UNSAFE_PATH_ARGUMENT",
                "message": "仅允许校核当前工程目录内的 DXF/DWG 文件。",
                "receipt_id": make_receipt_id("cad_audit"),
            }
        if not cand.is_file():
            return {
                "status": "error",
                "reason_code": "CAD_FILE_NOT_FOUND",
                "message": f"未找到文件: {cand.name}",
                "receipt_id": make_receipt_id("cad_audit"),
            }
        raw_bytes = cand.read_bytes()
        filename = cand.name

    if not raw_bytes:
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_DXF_CONTENT",
            "message": "请提供 dxf_text、dxf_base64 或工程目录内 file_path。",
            "receipt_id": make_receipt_id("cad_audit"),
        }

    res = import_and_audit_dxf(
        raw_bytes,
        filename=filename,
        source_crs=args.get("source_crs"),
        target_crs=args.get("target_crs"),
        project_id=ctx.project_id,
    )
    out = dict(res)
    out.setdefault("receipt_id", make_receipt_id("cad_audit"))
    return out


def _handle_export_cad_dxf_bundle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.cad_dxf import build_cad_zip_bundle
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    scene, err = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    if scene is None:
        return {
            "status": "insufficient_data",
            "reason_code": err or "SCENE_NOT_FOUND",
            "receipt_id": make_receipt_id("cad_exp"),
        }

    zip_bytes, receipt = build_cad_zip_bundle(
        scene,
        mode=str(args.get("mode") or "both"),
        include_titleblock=bool(args.get("include_titleblock", True)),
        include_hatch=bool(args.get("include_hatch", True)),
        include_dims=bool(args.get("include_dims", True)),
        origin=str(args.get("origin") or "ai"),
    )
    scene_id = str(scene.get("scene_id") or "scene")
    out_dir = ensure_export_dir(ctx)
    fname = f"ud_cad_{scene_id}_{uuid4().hex[:6]}.zip"
    out_path = out_dir / fname
    out_path.write_bytes(zip_bytes)

    try:
        SceneIRStore(ctx.project_dir, ctx.project_id).record_export(
            scene_id=scene_id,
            target_dcc="autocad",
            fmt="cad_dxf_zip",
            filename=fname,
            byte_size=len(zip_bytes),
            content_sha256=str(receipt.get("content_sha256") or ""),
            receipt=receipt,
        )
    except Exception:
        pass

    return {
        "status": "ok",
        "reason_code": "OK",
        "scene_id": scene_id,
        "export_path": str(out_path),
        "filename": fname,
        "bytes": len(zip_bytes),
        "receipt": receipt,
        "receipt_id": make_receipt_id("cad_exp"),
    }


def _handle_export_sketchup_bundle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore
    from desktop.backend.harness_modeling.sketchup_bridge import build_sketchup_zip_bundle

    scene, err = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    if scene is None:
        return {
            "status": "insufficient_data",
            "reason_code": err or "SCENE_NOT_FOUND",
            "receipt_id": make_receipt_id("su_exp"),
        }

    zip_bytes, receipt = build_sketchup_zip_bundle(
        scene,
        standard_day=str(args.get("standard_day") or "dahan"),
        origin=str(args.get("origin") or "ai"),
    )
    scene_id = str(scene.get("scene_id") or "scene")
    out_dir = ensure_export_dir(ctx)
    fname = f"ud_sketchup_{scene_id}_{uuid4().hex[:6]}.zip"
    out_path = out_dir / fname
    out_path.write_bytes(zip_bytes)

    try:
        SceneIRStore(ctx.project_dir, ctx.project_id).record_export(
            scene_id=scene_id,
            target_dcc="sketchup",
            fmt="sketchup_bundle_zip",
            filename=fname,
            byte_size=len(zip_bytes),
            content_sha256=str(receipt.get("content_sha256") or ""),
            receipt=receipt,
        )
    except Exception:
        pass

    return {
        "status": "ok",
        "reason_code": "OK",
        "scene_id": scene_id,
        "export_path": str(out_path),
        "filename": fname,
        "bytes": len(zip_bytes),
        "receipt": receipt,
        "receipt_id": make_receipt_id("su_exp"),
    }


def _handle_export_blender_bundle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.blender_bridge import (
        build_blender_zip_bundle,
        run_blender_headless,
    )
    from desktop.backend.harness_modeling.scene_ir import SceneIRStore

    scene, err = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    if scene is None:
        return {
            "status": "insufficient_data",
            "reason_code": err or "SCENE_NOT_FOUND",
            "receipt_id": make_receipt_id("bl_exp"),
        }

    standard_day = str(args.get("standard_day") or "dahan")
    zip_bytes, receipt = build_blender_zip_bundle(
        scene,
        standard_day=standard_day,
        origin=str(args.get("origin") or "ai"),
    )
    scene_id = str(scene.get("scene_id") or "scene")
    out_dir = ensure_export_dir(ctx)
    fname = f"ud_blender_{scene_id}_{uuid4().hex[:6]}.zip"
    out_path = out_dir / fname
    out_path.write_bytes(zip_bytes)

    headless_res = None
    if bool(args.get("run_headless_render", False)):
        headless_res = run_blender_headless(scene, out_dir, standard_day=standard_day)

    try:
        SceneIRStore(ctx.project_dir, ctx.project_id).record_export(
            scene_id=scene_id,
            target_dcc="blender",
            fmt="blender_bundle_zip",
            filename=fname,
            byte_size=len(zip_bytes),
            content_sha256=str(receipt.get("content_sha256") or ""),
            receipt=receipt,
        )
    except Exception:
        pass

    out: dict[str, Any] = {
        "status": "ok",
        "reason_code": "OK",
        "scene_id": scene_id,
        "export_path": str(out_path),
        "filename": fname,
        "bytes": len(zip_bytes),
        "receipt": receipt,
        "receipt_id": make_receipt_id("bl_exp"),
    }
    if headless_res is not None:
        out["headless_result"] = headless_res
        if headless_res.get("status") == "ok" and headless_res.get("image_path"):
            out["image_path"] = headless_res["image_path"]
            out["artifact_images"] = [str(headless_res["image_path"])]
    return out


def _handle_inspect_dcc_bridges(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.dcc_manager import DCCBridgeError, DCCBridgeManager

    try:
        mgr = DCCBridgeManager(
            host=str(args.get("host") or "127.0.0.1"),
            token=args.get("bridge_token"),
        )
        res = mgr.get_bridges_status()
        res["receipt_id"] = make_receipt_id("dcc_stat")
        return res
    except DCCBridgeError as exc:
        return {
            "status": "blocked",
            "reason_code": exc.code,
            "message": exc.message,
            "receipt_id": make_receipt_id("dcc_stat"),
        }


def _handle_sync_live_dcc_scene(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.dcc_manager import DCCBridgeError, DCCBridgeManager

    scene, err = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    if scene is None:
        return {
            "status": "insufficient_data",
            "reason_code": err or "SCENE_NOT_FOUND",
            "receipt_id": make_receipt_id("dcc_sync"),
        }

    try:
        mgr = DCCBridgeManager(
            host=str(args.get("host") or "127.0.0.1"),
            token=args.get("bridge_token"),
        )
        return mgr.sync_scene(
            str(args["target"]),
            scene,
            port=args.get("port"),
            standard_day=str(args.get("standard_day") or "dahan"),
            camera_preset=str(args.get("camera_preset") or "Birdseye_SW"),
        )
    except DCCBridgeError as exc:
        return {
            "status": "blocked",
            "reason_code": exc.code,
            "message": exc.message,
            "receipt_id": make_receipt_id("dcc_sync"),
        }


def _handle_capture_dcc_viewport(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_modeling.dcc_manager import DCCBridgeError, DCCBridgeManager

    scene: dict[str, Any] | None = None
    try:
        scene, _ = _resolve_scene_for_tool(ctx, args.get("scene_id"))
    except Exception:
        scene = None

    try:
        mgr = DCCBridgeManager(
            host=str(args.get("host") or "127.0.0.1"),
            token=args.get("bridge_token"),
        )
        res = mgr.capture_viewport(
            str(args.get("target") or "sketchup"),
            scene,
            port=args.get("port"),
            camera_preset=str(args.get("camera_preset") or "Birdseye_SW"),
            width=int(args.get("width", 960)),
            height=int(args.get("height", 640)),
            fallback_white_model=bool(args.get("fallback_white_model", True)),
            output_dir=ensure_export_dir(ctx),
            project_id=ctx.project_id,
        )
        # Keep LLM JSON compact; `agent_loop.py` reads PNG from `image_path` / `artifact_images`
        compact = {k: v for k, v in res.items() if k != "vision_data_url"}
        return compact
    except DCCBridgeError as exc:
        return {
            "status": "blocked",
            "reason_code": exc.code,
            "message": exc.message,
            "receipt_id": make_receipt_id("dcc_cap"),
        }


def build_modeling_tool_defs() -> tuple[ToolDef, ...]:
    """Return the 10 immutable schema-verified ToolDefs for `pack_modeling_dcc`."""
    return (
        ToolDef(
            name="build_scene_ir_from_project",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="构建统一三维场景模型 IR",
            description="只读提取当前项目红线、地块、现状/拟建建筑、道路与绿地水体，编译为 CityJSON 2.0 CGCS2000 局部米制三维场景 IR 快照。",
            input_schema={
                "type": "object",
                "properties": {
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "include_existing_buildings": {"type": "boolean"},
                    "massing_study_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "crs_mode": {"type": "string", "enum": ["cgcs2000_3deg", "cgcs2000_6deg"]},
                    "persist": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_build_scene_ir,
        ),
        ToolDef(
            name="edit_scene_ir_semantic",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="语义参数化编辑三维场景 IR",
            description="基于 stable_uid/building_id 语义操作（裙房/塔楼层数、屋顶形式、退界、材质、相机）调整三维场景，自动重算 FAR/BCR/GFA，严禁手写原始坐标。",
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "operations": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 50,
                        "items": {"type": "object"},
                    },
                    "persist": {"type": "boolean"},
                },
                "required": ["operations"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_edit_scene_ir_semantic,
        ),
        ToolDef(
            name="raytrace_scene_3d_physics",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="真 3D 网格光线追踪物理求解",
            description="基于 trimesh 真实三维网格执行 GB 50180 真 3D 日照时长、开敞空间天空开阔度 (SVF) 及 3D 视线通廊遮挡检测。",
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "standard_day": {
                        "type": "string",
                        "enum": [
                            "dahan",
                            "dongzhi",
                            "winter_solstice_north",
                            "winter_solstice_south",
                            "equinox",
                        ],
                    },
                    "step_minutes": {"type": "integer", "minimum": 5, "maximum": 60},
                    "required_hours": {"type": "number", "minimum": 0.0, "maximum": 12.0},
                    "svf_grid_step_m": {"type": "number", "minimum": 5.0, "maximum": 100.0},
                    "view_corridor": {"type": "object"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_raytrace_scene_3d,
        ),
        ToolDef(
            name="audit_imported_cad_dxf",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="校核导入 CAD DXF 图纸",
            description="解析导入的 AutoCAD DXF（自动拦截二进制 DWG 并给出转换指引），输出图层清单、单位量纲诊断、多段线闭合率与地块面积审计。",
            input_schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "minLength": 1, "maxLength": 160},
                    "dxf_text": {"type": "string", "maxLength": 2_000_000},
                    "dxf_base64": {"type": "string", "maxLength": 4_000_000},
                    "file_path": {"type": "string", "minLength": 1, "maxLength": 512},
                    "source_crs": {"type": "string", "minLength": 2, "maxLength": 64},
                    "target_crs": {"type": "string", "minLength": 2, "maxLength": 64},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_audit_imported_cad_dxf,
        ),
        ToolDef(
            name="export_cad_dxf_bundle",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="导出国标双向 CAD DXF 交付包",
            description="编译 10 图层国标 2D 平面 DXF（含填充/标注/经济技术指标表/A3 图框）+ 3D 3DFACE 实体 DXF + CGCS2000 .prj 压缩包至工程导出目录。",
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "mode": {"type": "string", "enum": ["both", "2d", "3d"]},
                    "include_titleblock": {"type": "boolean"},
                    "include_hatch": {"type": "boolean"},
                    "include_dims": {"type": "boolean"},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_export_cad_dxf_bundle,
        ),
        ToolDef(
            name="export_sketchup_bundle",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="导出 SketchUp 深度建模包 (.dae + .rb)",
            description="导出含语义 Collada (.dae)、OBJ/MTL、原生 SketchUp Ruby 建模脚本 (build_urban_scene.rb，含标签/分组/阴影/相机页) 与原点元数据的 ZIP 包。",
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "standard_day": {"type": "string", "enum": ["dahan", "dongzhi"]},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_export_sketchup_bundle,
        ),
        ToolDef(
            name="export_blender_bundle",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="导出 Blender 建模包 (.glb + bpy)",
            description="导出 glTF 2.0 (.glb)、原生 Blender bpy 脚本（含集合分层、Principled BSDF、GB 50180 太阳光与机位）及可选本机无头渲染。",
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "standard_day": {"type": "string", "enum": ["dahan", "dongzhi"]},
                    "run_headless_render": {"type": "boolean"},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_export_blender_bundle,
        ),
        ToolDef(
            name="inspect_dcc_bridges",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="探测本机 DCC 实时桥接状态",
            description="只读探测本机回环 (127.0.0.1) 上 SketchUp (19831)、Blender (19832) 与 AutoCAD (19833) 实时桥接及无头 Blender 可用性。",
            input_schema={
                "type": "object",
                "properties": {
                    "host": {"type": "string", "minLength": 1, "maxLength": 64},
                    "bridge_token": {"type": "string", "maxLength": 128},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_dcc_bridges,
        ),
        ToolDef(
            name="sync_live_dcc_scene",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="实时同步三维场景至本机建模软件",
            description="通过本机回环 JSON-RPC 桥接将 Scene IR 实时推送至正在运行的 SketchUp/Blender/AutoCAD（external_write，任何模式下均需人工确认）。",
            input_schema={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["sketchup", "blender", "autocad"]},
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "host": {"type": "string", "minLength": 1, "maxLength": 64},
                    "port": {"type": "integer", "minimum": 1024, "maximum": 65535},
                    "bridge_token": {"type": "string", "maxLength": 128},
                    "standard_day": {"type": "string", "enum": ["dahan", "dongzhi"]},
                    "camera_preset": {"type": "string", "minLength": 1, "maxLength": 64},
                },
                "required": ["target"],
                "additionalProperties": False,
            },
            risk_level="external_write",
            requires_approval_in_balanced=True,
            handler=_handle_sync_live_dcc_scene,
        ),
        ToolDef(
            name="capture_dcc_viewport",
            pack_id=PACK_MODELING_DCC.pack_id,
            title="抓取三维视口图像用于多模态视觉审图",
            description="从运行中的 SketchUp/Blender/AutoCAD 抓取 PNG 视口（离线时自动降级为确定性白模视图），输出可供多模态模型审图的 PNG 成果路径。",
            input_schema={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["sketchup", "blender", "autocad"]},
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "host": {"type": "string", "minLength": 1, "maxLength": 64},
                    "port": {"type": "integer", "minimum": 1024, "maximum": 65535},
                    "bridge_token": {"type": "string", "maxLength": 128},
                    "camera_preset": {"type": "string", "minLength": 1, "maxLength": 64},
                    "width": {"type": "integer", "minimum": 320, "maximum": 1920},
                    "height": {"type": "integer", "minimum": 240, "maximum": 1280},
                    "fallback_white_model": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_capture_dcc_viewport,
        ),
    )


def register(registry: ToolRegistry) -> None:
    """Register `pack_modeling_dcc` and its 10 schema-verified tools onto `registry`."""
    if registry.get_pack(PACK_MODELING_DCC.pack_id) is None:
        registry.register_pack(PACK_MODELING_DCC)
    for tdef in build_modeling_tool_defs():
        if registry.get(tdef.name) is None:
            registry.register_tool(tdef)
