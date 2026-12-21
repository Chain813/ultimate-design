"""Pack 7 (`pack_visual_delivery`, 6 tools): white model, camera check, thematic board, narrative V5, CGCS2000 export, Stage 11 sync."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from desktop.backend.harness_core.tool_packs import (
    ensure_export_dir,
    make_receipt_id,
    read_layer_features_ro,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
    ToolRisk,
)

PACK_VISUAL_DELIVERY = ToolPack(
    pack_id="pack_visual_delivery",
    title="图面表达与法定交付同步",
    description="本地零费用白模出图、相机一致性校验、GB 45438 多联专题展板排版、校核器 5 零矛盾说明书、CGCS2000 矢量导出与 Stage 11 台账对账同步。",
    default_loaded_for_modes=(),
)


def _stage11_risk_resolver(arguments: dict[str, Any]) -> ToolRisk:
    mode = str((arguments or {}).get("mode") or "diff").strip().lower()
    return "external_write" if mode == "commit" else "read_only"


def _collect_export_fc(ctx: ToolContext, source: str) -> dict[str, Any] | None:
    if source == "last_massing" and isinstance(ctx.extra.get("last_massing_eval"), dict):
        comp = ctx.extra["last_massing_eval"].get("comparison") or {}
        va = comp.get("variant_a") or {}
        fc = va.get("features")
        if isinstance(fc, dict) and fc.get("features"):
            return fc
    layer = source if source in ("plots", "buildings", "boundary", "roads", "landuse") else "plots"
    feats, _ = read_layer_features_ro(ctx, layer, limit=300)
    valid = [f for f in feats if isinstance(f.get("geometry"), dict)]
    if not valid and source == "last_massing":
        for fallback in ("plots", "buildings", "boundary"):
            feats, _ = read_layer_features_ro(ctx, fallback, limit=300)
            valid = [f for f in feats if isinstance(f.get("geometry"), dict)]
            if valid:
                break
    if not valid:
        return None
    return {"type": "FeatureCollection", "features": valid}


def _handle_render_white_model_view(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    view_preset = str(args.get("view_preset") or "birdseye_sw")
    mode = str(args.get("mode") or "white_model")
    width = int(args.get("width", 800))
    height = int(args.get("height", 560))

    cached = ctx.extra.get("last_massing_eval") if isinstance(ctx.extra.get("last_massing_eval"), dict) else None
    parcel_geom = cached.get("parcel_geometry") if cached else None
    massing_fc = ((cached.get("comparison") or {}).get("variant_a") or {}).get("features") if cached else None

    if parcel_geom is None:
        pfeats, _ = read_layer_features_ro(ctx, "plots", limit=5)
        if not pfeats:
            pfeats, _ = read_layer_features_ro(ctx, "boundary", limit=5)
        if pfeats and isinstance(pfeats[0].get("geometry"), dict):
            parcel_geom = pfeats[0]["geometry"]

    if massing_fc is None:
        bfeats, _ = read_layer_features_ro(ctx, "buildings", limit=100)
        valid_b = [f for f in bfeats if isinstance(f.get("geometry"), dict)]
        if valid_b:
            massing_fc = {"type": "FeatureCollection", "features": valid_b}

    if parcel_geom is None and massing_fc is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_SCENE_GEOMETRY_FOR_WHITE_MODEL",
            "message": "缺少地块或体块几何，无法渲染本地白模预览。",
            "receipt_id": make_receipt_id("white_model"),
        }

    # Lazy import heavy matplotlib/renderer only when invoked
    fallback_geom = parcel_geom or (massing_fc["features"][0]["geometry"] if (massing_fc and massing_fc.get("features")) else None)
    fc_in = massing_fc or {"type": "FeatureCollection", "features": []}
    out_dir = ensure_export_dir(ctx)
    fname = f"white_model_{view_preset}_{uuid4().hex[:8]}.png"
    out_path = out_dir / fname

    if ctx.engine is not None:
        from desktop.backend.harness_s4.engine import render_massing_white_model

        png_bytes, meta = render_massing_white_model(
            ctx.engine,
            ctx.project_id,
            fallback_geom,
            fc_in,
            mode=mode,
            view_preset=view_preset,
            width=width,
            height=height,
        )
        out_path.write_bytes(png_bytes)
    else:
        from shapely import force_2d
        from shapely.geometry import shape
        from src.engines.white_model_renderer import render_scene_white_model

        parcel_g = force_2d(shape(fallback_geom))
        pb = parcel_g.bounds
        pad_lon = max(0.0008, (pb[2] - pb[0]) * 0.45)
        pad_lat = max(0.0008, (pb[3] - pb[1]) * 0.45)
        focus_bbox = (pb[0] - pad_lon, pb[1] - pad_lat, pb[2] + pad_lon, pb[3] + pad_lat)

        boundary_rings: list[list[tuple[float, float]]] = []
        p0 = parcel_g if parcel_g.geom_type == "Polygon" else max(parcel_g.geoms, key=lambda p: p.area)
        boundary_rings.append([(float(x), float(y)) for x, y in p0.exterior.coords])

        kept_buildings: list[dict[str, Any]] = []
        for feat in (fc_in.get("features") or []):
            geom_raw = feat.get("geometry")
            if not isinstance(geom_raw, dict):
                continue
            props = feat.get("properties") or {}
            g = force_2d(shape(geom_raw))
            polys = [g] if g.geom_type == "Polygon" else (list(g.geoms) if g.geom_type == "MultiPolygon" else [])
            for idx, p in enumerate(polys):
                ring = [(float(x), float(y)) for x, y in p.exterior.coords]
                kept_buildings.append({
                    "building_id": str(props.get("feature_ref") or feat.get("id") or f"bldg_{idx}"),
                    "footprint": ring,
                    "floors": max(1, int(props.get("top_floors") or props.get("floors") or 3)),
                    "height_m": max(3.0, float(props.get("height_m") or props.get("height") or 12.0)),
                    "is_historical": bool(props.get("is_historical", False)),
                    "prop_style": "proposed_massing" if props.get("op") == "massing" else "normal",
                    "centroid": (float(p.centroid.x), float(p.centroid.y)),
                })

        roads_scene: list[dict[str, Any]] = []
        rfeats, _ = read_layer_features_ro(ctx, "roads", limit=400)
        for rf in rfeats:
            if not isinstance(rf.get("geometry"), dict):
                continue
            rg = force_2d(shape(rf["geometry"]))
            lines = [rg] if rg.geom_type == "LineString" else (list(rg.geoms) if rg.geom_type == "MultiLineString" else [])
            pts_lines = [[(float(x), float(y)) for x, y in ln.coords] for ln in lines if len(ln.coords) >= 2]
            if pts_lines:
                roads_scene.append({"lines": pts_lines, "level": 3, "fclass": ""})

        scene = {
            "scope": "bbox",
            "focus_bbox": focus_bbox,
            "boundary_bbox": focus_bbox,
            "buildings": kept_buildings,
            "roads": roads_scene,
            "water": [],
            "boundary_rings": boundary_rings,
            "selected_plot": None,
        }
        meta = render_scene_white_model(
            scene,
            out_path,
            mode=mode,
            view_preset=view_preset,
            width=max(320, min(1280, int(width))),
            height=max(240, min(960, int(height))),
        )
        png_bytes = out_path.read_bytes()

    return {
        "status": "ok",
        "reason_code": "OK",
        "zero_paid_api_cost": True,
        "image_path": str(out_path),
        "filename": fname,
        "bytes": len(png_bytes),
        "width": width,
        "height": height,
        "view_preset": view_preset,
        "camera_meta": meta,
        "artifact_images": [{"path": str(out_path), "label": f"White Model ({view_preset})", "mime_type": "image/png"}],
        "receipt_id": make_receipt_id("white_model"),
    }


def _handle_verify_camera_consistency(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_s6.camera_compare import compare_camera_params

    res = compare_camera_params(args["white_cam"], args["render_cam"])
    out = dict(res)
    out["receipt_id"] = make_receipt_id("cam_check")
    return out


def _handle_compose_thematic_board(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_s6.cartography import render_thematic_board

    fc = _collect_export_fc(ctx, "last_massing")
    if fc is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_FEATURES_FOR_BOARD",
            "message": "缺少可排版的矢量或体块图层，无法生成专题对比展板。",
            "receipt_id": make_receipt_id("board"),
        }

    panel_titles = args.get("panel_titles") or ["方案空间平面"]
    panels = [{"title": str(t), "features": fc} for t in panel_titles[:4]]
    fmt = str(args.get("fmt") or "png").lower()
    raw_bytes, meta = render_thematic_board(
        panels,
        title=str(args.get("title") or "城市设计专题对比板"),
        fmt=fmt,
        width_px=int(args.get("width_px", 1200)),
        height_px=int(args.get("height_px", 720)),
        dpi=int(args.get("dpi", 150)),
        origin=str(args.get("origin") or "ai"),
        project_id=ctx.project_id,
    )
    out_dir = ensure_export_dir(ctx)
    fname = f"thematic_board_{uuid4().hex[:8]}.{fmt}"
    out_path = out_dir / fname
    out_path.write_bytes(raw_bytes)

    artifact_images = (
        [{"path": str(out_path), "label": str(args.get("title") or "专题展板"), "mime_type": "image/png"}]
        if fmt == "png"
        else []
    )
    return {
        "status": "ok",
        "reason_code": "OK",
        "export_path": str(out_path),
        "filename": fname,
        "format": fmt,
        "bytes": len(raw_bytes),
        "gb45438_metadata": meta,
        "artifact_images": artifact_images,
        "receipt_id": make_receipt_id("board"),
    }


def _handle_verify_and_draft_narrative(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_s6.narrative_v5 import verify_and_fill_narrative

    receipt: dict[str, Any] = {}
    cached = ctx.extra.get("last_massing_eval")
    if isinstance(cached, dict):
        va_m = ((cached.get("comparison") or {}).get("variant_a") or {}).get("metrics") or {}
        for k in ("far", "building_density_pct", "max_height_m", "green_ratio_pct", "demolition_ratio_pct"):
            if k in va_m:
                receipt[k] = va_m[k]
    if isinstance(args.get("metric_receipt"), dict):
        receipt.update(args["metric_receipt"])
    if not receipt:
        receipt = {"far": None, "building_density_pct": None}

    units = {
        "building_density_pct": "%",
        "max_height_m": "m",
        "green_ratio_pct": "%",
        "demolition_ratio_pct": "%",
        **(args.get("units") or {}),
    }
    res = verify_and_fill_narrative(
        str(args.get("template_text") or ""),
        receipt,
        units=units,
        origin=str(args.get("origin") or "ai"),
        project_id=ctx.project_id,
    )
    out = dict(res)
    out["receipt_id"] = make_receipt_id("narrative_v5")
    return out


def _handle_export_cgcs2000_vector(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_s6.vector_export import export_vector_cgcs2000

    source = str(args.get("source") or "last_massing")
    fc = _collect_export_fc(ctx, source)
    if fc is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_FEATURES_FOR_VECTOR_EXPORT",
            "source": source,
            "receipt_id": make_receipt_id("vec_export"),
        }

    raw_bytes, filename, media_type, meta = export_vector_cgcs2000(
        fc,
        fmt=str(args.get("fmt") or "gpkg"),
        crs_mode=str(args.get("crs_mode") or "cgcs2000_3deg"),
        explicit_epsg=args.get("explicit_epsg"),
        origin=str(args.get("origin") or "ai"),
        project_id=ctx.project_id,
        layer_name=str(args.get("layer_name") or "harness_proposal"),
    )
    out_dir = ensure_export_dir(ctx)
    out_path = out_dir / filename
    out_path.write_bytes(raw_bytes)

    return {
        "status": "ok",
        "reason_code": "OK",
        "export_path": str(out_path),
        "filename": filename,
        "media_type": media_type,
        "bytes": len(raw_bytes),
        "feature_count": len(fc.get("features") or []),
        "metadata": meta,
        "receipt_id": make_receipt_id("vec_export"),
    }


def _handle_stage11_phasing_sync(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.harness_s6.phasing_sync import build_phasing_diff, commit_phasing_sync

    mode = str(args.get("mode") or "diff").strip().lower()
    if mode == "diff":
        try:
            res = build_phasing_diff(ctx.project_id, Path(ctx.project_dir))
            return {
                **res,
                "mode": "diff",
                "receipt_id": make_receipt_id("s11_diff"),
            }
        except HTTPException as exc:
            return {
                "status": "insufficient_data",
                "reason_code": f"STAGE11_HTTP_{exc.status_code}",
                "mode": "diff",
                "message": str(exc.detail),
                "receipt_id": make_receipt_id("s11_diff"),
            }

    # mode == "commit" (gated as external_write by risk_resolver)
    try:
        res = commit_phasing_sync(
            ctx.project_id,
            revision=str(args.get("revision") or ""),
            target_plot_id=args.get("target_plot_id"),
            accepted_edits=list(args.get("accepted_edits") or []),
            human_reviewed=bool(args.get("human_reviewed", False)),
            preserve_unselected_manual=bool(args.get("preserve_unselected_manual", True)),
            confirm_write_stage11=bool(args.get("confirm_write_stage11", False)),
        )
        return {
            **res,
            "mode": "commit",
            "receipt_id": make_receipt_id("s11_commit"),
        }
    except HTTPException as exc:
        return {
            "status": "blocked",
            "reason_code": f"STAGE11_COMMIT_HTTP_{exc.status_code}",
            "mode": "commit",
            "message": str(exc.detail),
            "receipt_id": make_receipt_id("s11_commit"),
        }


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_VISUAL_DELIVERY)

    registry.register_tool(
        ToolDef(
            name="render_white_model_view",
            pack_id=PACK_VISUAL_DELIVERY.pack_id,
            title="渲染本地白模体块视图",
            description="本地零 API 费用渲染体块或现状建筑白模 PNG 视图，供视觉检查与汇报附图使用。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "view_preset": {"type": "string", "minLength": 1, "maxLength": 48},
                    "mode": {"type": "string", "enum": ["white_model", "wireframe", "massing_preview"]},
                    "width": {"type": "integer", "minimum": 320, "maximum": 2048},
                    "height": {"type": "integer", "minimum": 240, "maximum": 1536},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_render_white_model_view,
        )
    )

    registry.register_tool(
        ToolDef(
            name="verify_camera_consistency",
            pack_id=PACK_VISUAL_DELIVERY.pack_id,
            title="校验白模与渲染图相机一致性",
            description="比对白模视图与渲染图相机方位角、俯仰角及视场角参数，识别透视失真或镜头漂移。",
            input_schema={
                "type": "object",
                "properties": {
                    "white_cam": {"type": "object"},
                    "render_cam": {"type": "object"},
                },
                "required": ["white_cam", "render_cam"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_verify_camera_consistency,
        )
    )

    registry.register_tool(
        ToolDef(
            name="compose_thematic_board",
            pack_id=PACK_VISUAL_DELIVERY.pack_id,
            title="排版多联专题对比展板",
            description="按 GB 45438-2025 元数据规范与等比例尺投影排版导出 PNG/SVG/PDF 多联城市设计专题展板至项目导出目录。",
            input_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "fmt": {"type": "string", "enum": ["png", "svg", "pdf"]},
                    "width_px": {"type": "integer", "minimum": 600, "maximum": 3600},
                    "height_px": {"type": "integer", "minimum": 400, "maximum": 2400},
                    "dpi": {"type": "integer", "minimum": 72, "maximum": 300},
                    "panel_titles": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 64},
                        "minItems": 1,
                        "maxItems": 4,
                    },
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_compose_thematic_board,
        )
    )

    registry.register_tool(
        ToolDef(
            name="verify_and_draft_narrative",
            pack_id=PACK_VISUAL_DELIVERY.pack_id,
            title="校核器 5 说明书占位回填",
            description="执行校核器 5 零矛盾校验：拦截手写数字与未知占位符，严格按本地机算回执回填规划说明书草稿。",
            input_schema={
                "type": "object",
                "properties": {
                    "template_text": {"type": "string", "maxLength": 4000},
                    "metric_receipt": {"type": "object"},
                    "units": {"type": "object"},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_verify_and_draft_narrative,
        )
    )

    registry.register_tool(
        ToolDef(
            name="export_cgcs2000_vector",
            pack_id=PACK_VISUAL_DELIVERY.pack_id,
            title="导出 CGCS2000 规范矢量成果",
            description="将方案或场地矢量导出为 CGCS2000 坐标系下的 GPKG/GeoJSON/SHP/GB 五层 DXF（含 .prj）至项目导出目录。",
            input_schema={
                "type": "object",
                "properties": {
                    "fmt": {"type": "string", "enum": ["gpkg", "geojson", "shp", "dxf"]},
                    "crs_mode": {"type": "string", "enum": ["cgcs2000_geo", "cgcs2000_3deg", "cgcs2000_6deg", "explicit_epsg"]},
                    "explicit_epsg": {"type": "string", "minLength": 4, "maxLength": 24},
                    "layer_name": {"type": "string", "minLength": 1, "maxLength": 64},
                    "source": {"type": "string", "enum": ["last_massing", "plots", "buildings", "boundary"]},
                    "origin": {"type": "string", "enum": ["human", "ai", "ai_edited"]},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_export_cgcs2000_vector,
        )
    )

    registry.register_tool(
        ToolDef(
            name="stage11_phasing_sync",
            pack_id=PACK_VISUAL_DELIVERY.pack_id,
            title="Stage 11 分期台账对账与同步",
            description=(
                "与 Stage 11 正式分期台账进行只读差异比对（mode='diff'，read_only 自动放行）或带乐观锁的三方确认写入"
                "（mode='commit'，external_write 强制人工审批）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["diff", "commit"]},
                    "revision": {"type": "string", "maxLength": 128},
                    "target_plot_id": {"type": "string", "maxLength": 128},
                    "accepted_edits": {"type": "array", "maxItems": 100},
                    "human_reviewed": {"type": "boolean"},
                    "preserve_unselected_manual": {"type": "boolean"},
                    "confirm_write_stage11": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="external_write",
            requires_approval_in_balanced=True,
            risk_resolver=_stage11_risk_resolver,
            handler=_handle_stage11_phasing_sync,
        )
    )
