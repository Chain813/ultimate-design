"""L5-C Extension Pack (`pack_reporting_media`, 6 Schema-Verified Tools).

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`
bringing the catalog to **9 packs / 53 tools** (`include_extensions=False` remains strictly 7 packs / 37 tools).

6 Tools (all `additionalProperties: False`):
1. `assemble_delivery_dossier` (`read_only`)
2. `generate_full_report_docx` (`proposal_write`)
3. `generate_presentation_pptx` (`proposal_write`)
4. `render_deck_visual_preview` (`read_only` — vision-ready PNG `vision_image_path` / `artifact_images`)
5. `render_flythrough_video_local` (`proposal_write` — ¥0 local MP4 / GIF fallback)
6. `generate_ai_cinematic_video` (`paid_media` — ALWAYS `ask` even under `auto_sandbox` with transparent RMB quote!)
"""
from __future__ import annotations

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

PACK_REPORTING_MEDIA = ToolPack(
    pack_id="pack_reporting_media",
    title="完整成果文本、设计院汇报 PPT 与双轨视频交付",
    description=(
        "组装统一只读项目交付底账，生成 27 节 Verifier-5 零矛盾城市设计完整文本 (.docx)、"
        "8 版式设计院 16:9 汇报文稿 (.pptx) 及 4×2 视觉审图预览表、零成本三维白模日照漫游视频 (.mp4) "
        "与付费审批门控 AI 电影级漫游视频（全链路嵌入 GB 45438-2025 合规标识）。"
    ),
    default_loaded_for_modes=(),
)


def _delivery_export_dir(ctx: ToolContext) -> Path:
    d = ensure_export_dir(ctx) / "delivery"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _assemble_for_tool(ctx: ToolContext, args: dict[str, Any], *, generate_figures: bool = True) -> dict[str, Any]:
    from desktop.backend.harness_delivery.dossier import assemble_delivery_dossier

    return assemble_delivery_dossier(
        ctx.engine,
        ctx.project_dir,
        ctx.project_id,
        scene_id=args.get("scene_id") or ctx.extra.get("last_scene_id"),
        variant=str(args.get("variant") or "A"),
        title=args.get("title"),
        author=args.get("author"),
        institution=args.get("institution"),
        generate_figures=generate_figures,
    )


def _compact_dossier_for_llm(dossier: dict[str, Any]) -> dict[str, Any]:
    """Return a compact LLM-friendly dossier view with raw base64 PNG strings stripped."""
    figs = dossier.get("figures") if isinstance(dossier.get("figures"), dict) else {}
    out = {k: v for k, v in dossier.items() if k != "figures"}
    out["figures_available"] = [k for k, v in figs.items() if isinstance(v, str) and len(v) > 32]
    return out


def _record_bundle_safe(
    ctx: ToolContext,
    *,
    kind: str,
    filename: str,
    title: str,
    origin: str,
    status: str,
    contradiction_count: int,
    byte_size: int,
    content_sha256: str,
    receipt: dict[str, Any],
) -> str | None:
    try:
        from desktop.backend.harness_delivery.dossier import DeliveryBundleStore

        rec = DeliveryBundleStore(ctx.project_dir, ctx.project_id).record_bundle(
            kind=kind,
            filename=filename,
            title=title,
            origin=origin,
            status=status,
            contradiction_count=contradiction_count,
            byte_size=byte_size,
            content_sha256=content_sha256,
            receipt=receipt,
        )
        return str(rec.get("bundle_id") or "")
    except Exception:
        return None


def _handle_assemble_delivery_dossier(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    dossier = _assemble_for_tool(
        ctx,
        args,
        generate_figures=bool(args.get("generate_figures", True)),
    )
    ctx.extra["last_dossier_id"] = str(dossier.get("dossier_id") or "")
    compact = _compact_dossier_for_llm(dossier)
    compact.setdefault("status", "ok")
    compact.setdefault("reason_code", "OK")
    compact["receipt_id"] = make_receipt_id("dossier")
    return compact


def _handle_generate_full_report_docx(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_delivery.report_docx import generate_full_report_docx

    dossier = _assemble_for_tool(ctx, args, generate_figures=True)
    mode = str(args.get("mode") or "deterministic")
    origin = str(args.get("origin") or ("ai" if mode == "ai_assisted" else "human"))
    allow_remote = bool(args.get("allow_remote_summary", ctx.allow_remote_summary))
    public_ok = bool(args.get("public_data_confirmed", ctx.public_data_confirmed))

    docx_bytes, meta = generate_full_report_docx(
        dossier,
        mode=mode,
        origin=origin,
        provider_mode=str(args.get("provider_mode") or "auto"),
        allow_remote_summary=allow_remote,
        public_data_confirmed=public_ok,
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
    )
    out_dir = _delivery_export_dir(ctx)
    fname = f"ud_report_{ctx.project_id}_{uuid4().hex[:6]}.docx"
    out_path = out_dir / fname
    out_path.write_bytes(docx_bytes)

    audit = meta.get("audit") if isinstance(meta.get("audit"), dict) else {}
    contradictions = int(audit.get("contradiction_count", 0))
    title = str(meta.get("title") or (dossier.get("project_meta") or {}).get("title") or ctx.project_id)
    bundle_id = _record_bundle_safe(
        ctx,
        kind="report_docx",
        filename=fname,
        title=title,
        origin=origin,
        status=str(meta.get("status") or "ok"),
        contradiction_count=contradictions,
        byte_size=len(docx_bytes),
        content_sha256=str(meta.get("content_sha256") or ""),
        receipt=meta,
    )
    return {
        "status": str(meta.get("status") or "ok"),
        "reason_code": "OK",
        "bundle_id": bundle_id,
        "export_path": str(out_path),
        "filename": fname,
        "bytes": len(docx_bytes),
        "section_count": int(meta.get("section_count") or 27),
        "contradiction_count": contradictions,
        "roundtrip_ok": bool(meta.get("roundtrip_ok", True)),
        "audit": audit,
        "gb45438": meta.get("gb45438"),
        "receipt_id": make_receipt_id("rep_docx"),
    }


def _handle_generate_presentation_pptx(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_delivery.deck_pptx import generate_presentation_pptx

    dossier = _assemble_for_tool(ctx, args, generate_figures=True)
    origin = str(args.get("origin") or "human")
    include_notes = bool(args.get("include_notes", True))

    pptx_bytes, meta = generate_presentation_pptx(
        dossier,
        origin=origin,
        include_notes=include_notes,
    )
    out_dir = _delivery_export_dir(ctx)
    fname = f"ud_deck_{ctx.project_id}_{uuid4().hex[:6]}.pptx"
    out_path = out_dir / fname
    out_path.write_bytes(pptx_bytes)

    bundle_id = _record_bundle_safe(
        ctx,
        kind="deck_pptx",
        filename=fname,
        title=str(meta.get("title") or ctx.project_id),
        origin=origin,
        status="ok",
        contradiction_count=int(meta.get("contradiction_count", 0)),
        byte_size=len(pptx_bytes),
        content_sha256=str(meta.get("content_sha256") or ""),
        receipt=meta,
    )
    return {
        "status": "ok",
        "reason_code": "OK",
        "bundle_id": bundle_id,
        "export_path": str(out_path),
        "filename": fname,
        "bytes": len(pptx_bytes),
        "slide_count": int(meta.get("slide_count") or 8),
        "table_count": int(meta.get("table_count") or 0),
        "picture_count": int(meta.get("picture_count") or 0),
        "roundtrip_ok": bool(meta.get("roundtrip_ok", True)),
        "slides_meta": meta.get("slides_meta") or [],
        "gb45438": meta.get("gb45438"),
        "receipt_id": make_receipt_id("deck_pptx"),
    }


def _handle_render_deck_visual_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_delivery.deck_pptx import render_deck_preview_sheet

    dossier = _assemble_for_tool(ctx, args, generate_figures=True)
    png_bytes, meta = render_deck_preview_sheet(dossier, origin=str(args.get("origin") or "human"))
    out_dir = _delivery_export_dir(ctx)
    fname = f"ud_deck_preview_{ctx.project_id}_{uuid4().hex[:6]}.png"
    out_path = out_dir / fname
    out_path.write_bytes(png_bytes)

    path_str = str(out_path)
    return {
        "status": "ok",
        "reason_code": "OK",
        "slide_count": int(meta.get("slide_count") or 8),
        "width": int(meta.get("width") or 0),
        "height": int(meta.get("height") or 0),
        "filename": fname,
        "vision_image_path": path_str,
        "image_path": path_str,
        "preview_path": path_str,
        "artifact_images": [path_str],
        "slides_meta": meta.get("slides_meta") or [],
        "gb45438": meta.get("gb45438"),
        "receipt_id": make_receipt_id("deck_prev"),
    }


def _load_scene_for_video(ctx: ToolContext, scene_id: str | None) -> dict[str, Any] | None:
    try:
        from desktop.backend.harness_modeling.scene_ir import SceneIRStore

        store = SceneIRStore(ctx.project_dir, ctx.project_id)
        sid = str(scene_id or ctx.extra.get("last_scene_id") or "").strip()
        if sid:
            loaded = store.get_scene(sid)
            if loaded is not None:
                return loaded
        recent = store.list_scenes(limit=1)
        if recent:
            return store.get_scene(str(recent[0]["scene_id"]))
    except Exception:
        return None
    return None


def _handle_render_flythrough_video_local(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_delivery.video_studio import render_local_flythrough_mp4

    dossier = _assemble_for_tool(ctx, args, generate_figures=True)
    scene_ir = _load_scene_for_video(ctx, args.get("scene_id") or dossier.get("scene_id"))
    origin = str(args.get("origin") or "human")

    media_bytes, meta = render_local_flythrough_mp4(
        dossier,
        scene_ir=scene_ir,
        duration_sec=int(args.get("duration_sec", 6)),
        fps=int(args.get("fps", 8)),
        width=int(args.get("width", 960)),
        height=int(args.get("height", 540)),
        standard_day=str(args.get("standard_day") or "dahan"),
        origin=origin,
    )
    fmt = str(meta.get("format") or "mp4")
    ext = "mp4" if fmt == "mp4" else "gif"
    out_dir = _delivery_export_dir(ctx)
    fname = f"ud_flythrough_{ctx.project_id}_{uuid4().hex[:6]}.{ext}"
    out_path = out_dir / fname
    out_path.write_bytes(media_bytes)

    bundle_id = _record_bundle_safe(
        ctx,
        kind="video_local_mp4" if ext == "mp4" else "video_local_gif",
        filename=fname,
        title=str(meta.get("title") or ctx.project_id),
        origin=origin,
        status=str(meta.get("status") or "ok"),
        contradiction_count=0,
        byte_size=len(media_bytes),
        content_sha256=str(meta.get("content_sha256") or ""),
        receipt=meta,
    )
    return {
        "status": str(meta.get("status") or "ok"),
        "reason_code": str(meta.get("reason_code") or "OK"),
        "bundle_id": bundle_id,
        "export_path": str(out_path),
        "filename": fname,
        "format": fmt,
        "fallback_used": bool(meta.get("fallback_used", False)),
        "valid_ftyp": bool(meta.get("valid_ftyp", False)),
        "duration_sec": int(meta.get("duration_sec") or 6),
        "fps": int(meta.get("fps") or 8),
        "bytes": len(media_bytes),
        "estimated_cost_cny": 0.0,
        "gb45438": meta.get("gb45438"),
        "receipt_id": make_receipt_id("vid_local"),
    }


def _handle_generate_ai_cinematic_video(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_delivery.video_studio import generate_ai_cinematic_video

    dossier = _assemble_for_tool(ctx, args, generate_figures=True)
    res = generate_ai_cinematic_video(
        dossier,
        prompt=str(args.get("prompt") or ""),
        resolution=str(args.get("resolution") or "720p"),
        duration_sec=int(args.get("duration_sec", 5)),
        aspect_ratio=str(args.get("aspect_ratio") or "16:9"),
        confirm_paid_media=bool(args.get("confirm_paid_media", False)),
        allow_remote_summary=bool(args.get("allow_remote_summary", ctx.allow_remote_summary)),
        public_data_confirmed=bool(args.get("public_data_confirmed", ctx.public_data_confirmed)),
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
    )
    if res.get("status") == "ok" and res.get("filename"):
        res["bundle_id"] = _record_bundle_safe(
            ctx,
            kind="video_ai_mp4",
            filename=str(res["filename"]),
            title=str((dossier.get("project_meta") or {}).get("title") or ctx.project_id),
            origin="ai",
            status="ok",
            contradiction_count=0,
            byte_size=int(res.get("bytes") or 0),
            content_sha256=str(res.get("content_sha256") or ""),
            receipt=res,
        )
    res.setdefault("receipt_id", make_receipt_id("vid_ai"))
    return res


def build_reporting_media_tool_defs() -> tuple[ToolDef, ...]:
    """Return the 6 immutable schema-verified ToolDefs for `pack_reporting_media`."""
    return (
        ToolDef(
            name="assemble_delivery_dossier",
            pack_id=PACK_REPORTING_MEDIA.pack_id,
            title="组装项目统一交付底账",
            description=(
                "严格只读采集 workspace.duckdb 与 harness-proposals.duckdb（S2 诊断/S4 强排/L4 法定校核/"
                "L5-B 三维场景/S5 博弈/Stage 11 实施），构建单源 metric_receipt 与高分辨率配图（缺失项严格保留 null）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "author": {"type": "string", "minLength": 1, "maxLength": 80},
                    "institution": {"type": "string", "minLength": 1, "maxLength": 100},
                    "generate_figures": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_assemble_delivery_dossier,
        ),
        ToolDef(
            name="generate_full_report_docx",
            pack_id=PACK_REPORTING_MEDIA.pack_id,
            title="生成 27 节零矛盾完整城市设计文本 (.docx)",
            description=(
                "基于统一交付底账与 Verifier-5 指标锁定生成涵盖 1–5 章全部 27 节的正式城市设计报告 (.docx)，"
                "保证 0 数字矛盾、缺失项标注「数据不足（未实测）」并嵌入 GB 45438-2025 显/隐式标识。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "author": {"type": "string", "minLength": 1, "maxLength": 80},
                    "institution": {"type": "string", "minLength": 1, "maxLength": 100},
                    "mode": {"type": "string", "enum": ["deterministic", "ai_assisted"]},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                    "provider_mode": {"type": "string", "minLength": 1, "maxLength": 32},
                    "allow_remote_summary": {"type": "boolean"},
                    "public_data_confirmed": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_generate_full_report_docx,
        ),
        ToolDef(
            name="generate_presentation_pptx",
            pack_id=PACK_REPORTING_MEDIA.pack_id,
            title="生成 8 版式设计院汇报演示文稿 (.pptx)",
            description=(
                "基于统一交付底账编译 16:9 宽屏 8 页设计院汇报 PPTX（封面/核心指标/现状诊断/空间结构/"
                "体量比选/法定光追校核/共识与留改拆/交付与合规附录），嵌入 GB 45438-2025 元数据并通过回环校验。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "author": {"type": "string", "minLength": 1, "maxLength": 80},
                    "institution": {"type": "string", "minLength": 1, "maxLength": 100},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                    "include_notes": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_generate_presentation_pptx,
        ),
        ToolDef(
            name="render_deck_visual_preview",
            pack_id=PACK_REPORTING_MEDIA.pack_id,
            title="渲染 8 页 PPT 4×2 视觉审图预览表",
            description=(
                "渲染全部 8 页汇报文稿的 4×2 高清 PNG 缩略总览图，返回 vision_image_path 与 artifact_images，"
                "支持多模态模型直接进行排版与信息层级视觉审图。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "author": {"type": "string", "minLength": 1, "maxLength": 80},
                    "institution": {"type": "string", "minLength": 1, "maxLength": 100},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_render_deck_visual_preview,
        ),
        ToolDef(
            name="render_flythrough_video_local",
            pack_id=PACK_REPORTING_MEDIA.pack_id,
            title="合成零成本三维白模日照漫游视频 (.mp4)",
            description=(
                "零费用（¥0）确定性渲染三维白模环绕巡航 + GB 50180 日照阴影推演（09:00→15:00）+ 指标字幕栏与 "
                "GB 45438 水印，通过本机 ffmpeg 编码标准 H.264 MP4（无 ffmpeg 时自动降级为 GIF）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "duration_sec": {"type": "integer", "minimum": 2, "maximum": 30},
                    "fps": {"type": "integer", "minimum": 4, "maximum": 24},
                    "width": {"type": "integer", "minimum": 480, "maximum": 1920},
                    "height": {"type": "integer", "minimum": 270, "maximum": 1080},
                    "standard_day": {"type": "string", "enum": ["dahan", "dongzhi"]},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_render_flythrough_video_local,
        ),
        ToolDef(
            name="generate_ai_cinematic_video",
            pack_id=PACK_REPORTING_MEDIA.pack_id,
            title="生成 AI 电影级方案漫游视频（付费媒体审批）",
            description=(
                "调用云端视频大模型（gemini-omni-1.2-flash）生成带原生音效的方案汇报漫游短片。"
                "属于 paid_media 风险级别，任何权限模式下均强制触发人工费用确认与审批，且需 confirm_paid_media=true。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 96},
                    "variant": {"type": "string", "enum": ["A", "B", "C"]},
                    "prompt": {"type": "string", "minLength": 1, "maxLength": 2000},
                    "resolution": {"type": "string", "enum": ["360p", "720p", "1080p", "4k"]},
                    "duration_sec": {"type": "integer", "minimum": 3, "maximum": 15},
                    "aspect_ratio": {"type": "string", "enum": ["16:9", "9:16"]},
                    "confirm_paid_media": {"type": "boolean"},
                    "allow_remote_summary": {"type": "boolean"},
                    "public_data_confirmed": {"type": "boolean"},
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
            risk_level="paid_media",
            requires_approval_in_balanced=True,
            estimated_cost_cny=2.52,
            handler=_handle_generate_ai_cinematic_video,
        ),
    )


def register(registry: ToolRegistry) -> None:
    """Register `pack_reporting_media` and its 6 schema-verified tools onto `registry`."""
    if registry.get_pack(PACK_REPORTING_MEDIA.pack_id) is None:
        registry.register_pack(PACK_REPORTING_MEDIA)
    for tdef in build_reporting_media_tool_defs():
        if registry.get(tdef.name) is None:
            registry.register_tool(tdef)
