"""Pack 2 (`pack_perception`, 6 tools): read-only site perception, GIS inventory, terrain & materials."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from desktop.backend.harness_core.tool_packs import (
    get_mcp_server,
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
from desktop.backend.harness_s5.readonly_mcp import _main_tables, _table_columns

PACK_PERCEPTION = ToolPack(
    pack_id="pack_perception",
    title="场地感知与现状核查",
    description="只读勘察项目元数据、现状矢量要素、数据质量完整度、地形坡度 DEM、建筑提取状态与本地项目资料检索。",
    default_loaded_for_modes=("general", "urban_renewal", "rural_village"),
)

_QUERYABLE_LAYERS = [
    "plots",
    "buildings",
    "roads",
    "landuse",
    "poi",
    "boundary",
    "water",
    "gvi",
    "fused_plots",
]


def _handle_get_authorized_project_meta(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    srv = get_mcp_server(ctx)
    res = srv._tool_get_meta(args)
    return {
        "status": "ok" if not res.get("workspace_locked") else "insufficient_data",
        "reason_code": "WORKSPACE_LOCKED" if res.get("workspace_locked") else "OK",
        **res,
        "receipt_id": make_receipt_id("project_meta"),
    }


def _handle_query_site_features(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    layer = str(args["layer"])
    limit = int(args.get("limit", 50))
    filter_id = args.get("filter_id")
    include_overlay = bool(args.get("include_overlay", True))

    features, source = read_layer_features_ro(
        ctx,
        layer,
        limit=limit,
        filter_id=str(filter_id) if filter_id is not None else None,
    )
    if source == "missing":
        return {
            "status": "insufficient_data",
            "reason_code": "NO_WORKSPACE_DB",
            "layer": layer,
            "feature_count": 0,
            "items": [],
            "receipt_id": make_receipt_id("query_feat"),
        }
    if not features:
        return {
            "status": "insufficient_data",
            "reason_code": "LAYER_EMPTY_OR_MISSING",
            "layer": layer,
            "workspace_source": source,
            "feature_count": 0,
            "items": [],
            "receipt_id": make_receipt_id("query_feat"),
        }

    items = [
        {"id": f["id"], "has_geometry": f["geometry"] is not None, "properties": f["properties"]}
        for f in features
    ]
    out: dict[str, Any] = {
        "status": "ok",
        "reason_code": "OK",
        "layer": layer,
        "workspace_source": source,
        "feature_count": len(items),
        "items": items[:limit],
        "receipt_id": make_receipt_id("query_feat"),
    }
    if include_overlay:
        geom_feats = [f for f in features if f.get("geometry") is not None]
        if geom_feats:
            out["overlay_geojson"] = {"type": "FeatureCollection", "features": geom_feats}
    return out


def _handle_inspect_site_data_quality(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    req_pid = args.get("project_id")
    if req_pid is not None and str(req_pid) != ctx.project_id:
        return {
            "status": "blocked",
            "reason_code": "UNAUTHORIZED_PROJECT_SCOPE",
            "receipt_id": make_receipt_id("data_qual"),
        }
    with open_workspace_ro(ctx) as (db, source):
        if db is None:
            return {
                "status": "insufficient_data",
                "reason_code": "WORKSPACE_UNAVAILABLE",
                "workspace_source": source,
                "layers": {},
                "receipt_id": make_receipt_id("data_qual"),
            }
        tables = _main_tables(db)
        core_layers = ("boundary", "plots", "buildings", "roads", "landuse", "poi", "gvi", "road_syntax_v2")
        inventory: dict[str, Any] = {}
        present_count = 0
        for tbl in core_layers:
            if tbl in tables:
                cnt = int(db.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0] or 0)
                cols = sorted(_table_columns(db, tbl))
                inventory[tbl] = {"present": cnt > 0, "count": cnt, "has_geom": "geom" in cols, "columns": cols[:20]}
                if cnt > 0:
                    present_count += 1
            else:
                inventory[tbl] = {"present": False, "count": 0, "has_geom": False, "columns": []}

        provenance: dict[str, Any] = {}
        if "stage_bus" in tables:
            try:
                rows = db.execute(
                    "SELECT key, payload_json FROM stage_bus WHERE stage_code = '00' AND key LIKE 'layer_source_%'"
                ).fetchall()
                for k, raw in rows:
                    provenance[str(k)] = safe_json_loads(raw, {})
            except Exception:
                pass

        completeness_pct = round(present_count / len(core_layers) * 100.0, 1)
        missing_layers = [k for k, v in inventory.items() if not v["present"]]
        return {
            "status": "ok" if present_count > 0 else "insufficient_data",
            "reason_code": "OK" if present_count > 0 else "EMPTY_WORKSPACE",
            "project_id": ctx.project_id,
            "workspace_source": source,
            "completeness_pct": completeness_pct,
            "present_core_layers": present_count,
            "total_core_layers": len(core_layers),
            "missing_layers": missing_layers,
            "layers": inventory,
            "provenance": provenance,
            "proposals_db_present": (Path(ctx.project_dir) / "harness-proposals.duckdb").is_file(),
            "materials_db_present": (Path(ctx.project_dir) / "project-materials.duckdb").is_file(),
            "receipt_id": make_receipt_id("data_qual"),
        }


def _find_dem_file(project_dir: Path, explicit_path: str | None) -> Path | None:
    if explicit_path:
        cand = Path(explicit_path)
        if not cand.is_absolute():
            cand = (project_dir / explicit_path).resolve()
        else:
            cand = cand.resolve()
        try:
            cand.relative_to(project_dir.resolve())
        except ValueError:
            return None
        if cand.is_file() and cand.suffix.lower() in (".tif", ".tiff", ".img", ".dem"):
            return cand
        return None

    for pattern in ("*dem*.tif", "*dem*.tiff", "*elev*.tif", "*srtm*.tif", "**/*.tif", "**/*.tiff"):
        for fp in project_dir.glob(pattern):
            if fp.is_file() and any(tok in fp.name.lower() for tok in ("dem", "elev", "srtm", "terrain", "dsm")):
                return fp
    return None


def _handle_analyze_terrain_slope(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    slope_thresh = float(args.get("slope_threshold_deg", 15.0))
    dem_file = _find_dem_file(Path(ctx.project_dir), args.get("dem_path"))
    if dem_file is None:
        return {
            "status": "insufficient_data",
            "reason_code": "DEM_MISSING",
            "message": "当前项目目录中未检测到合法 DEM/高程栅格文件（GeoTIFF），无法计算真实地形坡度（绝不补 0）。",
            "elevation_stats": None,
            "slope_stats": None,
            "receipt_id": make_receipt_id("terrain_slope"),
        }

    # Lazy import rasterio/numpy so app startup stays lightweight
    try:
        import numpy as np
        import rasterio
    except ImportError:
        return {
            "status": "insufficient_data",
            "reason_code": "RASTERIO_UNAVAILABLE",
            "message": "当前环境缺少 rasterio，无法读取 DEM 栅格。",
            "dem_file": dem_file.name,
            "receipt_id": make_receipt_id("terrain_slope"),
        }

    try:
        with rasterio.open(str(dem_file)) as src:
            arr = src.read(1).astype("float64")
            nodata = src.nodata
            if nodata is not None:
                arr = np.where(arr == nodata, np.nan, arr)
            valid = arr[np.isfinite(arr)]
            if valid.size == 0:
                return {
                    "status": "insufficient_data",
                    "reason_code": "DEM_ALL_NODATA",
                    "dem_file": dem_file.name,
                    "receipt_id": make_receipt_id("terrain_slope"),
                }
            res_x, res_y = abs(float(src.res[0])), abs(float(src.res[1]))
            # Convert degrees to approx meters if geographic CRS
            if src.crs and src.crs.is_geographic:
                mid_lat = 0.5 * (src.bounds.bottom + src.bounds.top)
                import math

                res_y_m = max(1.0, res_y * 111_320.0)
                res_x_m = max(1.0, res_x * 111_320.0 * max(0.2, math.cos(math.radians(mid_lat))))
            else:
                res_x_m, res_y_m = max(0.5, res_x), max(0.5, res_y)

            filled = np.where(np.isfinite(arr), arr, float(np.nanmedian(valid)))
            gy, gx = np.gradient(filled, res_y_m, res_x_m)
            slope_deg = np.degrees(np.arctan(np.hypot(gx, gy)))
            slope_valid = slope_deg[np.isfinite(arr)]

            steep_pct = round(float(np.mean(slope_valid > slope_thresh) * 100.0), 2)
            over_25_pct = round(float(np.mean(slope_valid > 25.0) * 100.0), 2)
            return {
                "status": "ok",
                "reason_code": "OK",
                "dem_file": dem_file.name,
                "crs": str(src.crs) if src.crs else None,
                "cell_size_m": [round(res_x_m, 2), round(res_y_m, 2)],
                "elevation_stats": {
                    "min_m": round(float(np.min(valid)), 2),
                    "max_m": round(float(np.max(valid)), 2),
                    "mean_m": round(float(np.mean(valid)), 2),
                    "relief_m": round(float(np.max(valid) - np.min(valid)), 2),
                },
                "slope_stats": {
                    "mean_deg": round(float(np.mean(slope_valid)), 2),
                    "p90_deg": round(float(np.percentile(slope_valid, 90)), 2),
                    "max_deg": round(float(np.max(slope_valid)), 2),
                    "threshold_deg": slope_thresh,
                    "above_threshold_pct": steep_pct,
                    "above_25deg_unbuildable_pct": over_25_pct,
                },
                "receipt_id": make_receipt_id("terrain_slope"),
            }
    except Exception as exc:
        return {
            "status": "insufficient_data",
            "reason_code": "DEM_READ_ERROR",
            "message": f"读取 DEM 失败: {exc}"[:200],
            "receipt_id": make_receipt_id("terrain_slope"),
        }


def _handle_inspect_building_extraction_status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    include_catalog = bool(args.get("include_catalog", False))
    with open_workspace_ro(ctx) as (db, source):
        if db is None:
            return {
                "status": "insufficient_data",
                "reason_code": "WORKSPACE_UNAVAILABLE",
                "workspace_source": source,
                "building_count": None,
                "receipt_id": make_receipt_id("bldg_status"),
            }
        tables = _main_tables(db)
        bldg_count = 0
        with_height = 0
        with_floors = 0
        historical_count = 0
        mean_height_m = None
        if "buildings" in tables:
            cols = _table_columns(db, "buildings")
            bldg_count = int(db.execute("SELECT COUNT(*) FROM buildings").fetchone()[0] or 0)
            if bldg_count > 0:
                if "height" in cols or "height_m" in cols:
                    hcol = "height_m" if "height_m" in cols else "height"
                    row = db.execute(
                        f'SELECT COUNT("{hcol}"), AVG("{hcol}") FROM buildings WHERE "{hcol}" IS NOT NULL AND isfinite("{hcol}") AND "{hcol}" > 0'
                    ).fetchone()
                    with_height = int(row[0] or 0)
                    mean_height_m = round(float(row[1]), 2) if (with_height > 0 and is_num(row[1])) else None
                if "floors" in cols:
                    with_floors = int(
                        db.execute("SELECT COUNT(*) FROM buildings WHERE floors IS NOT NULL AND floors > 0").fetchone()[0]
                        or 0
                    )
                if "is_historical" in cols:
                    historical_count = int(
                        db.execute("SELECT COUNT(*) FROM buildings WHERE COALESCE(is_historical, FALSE) = TRUE").fetchone()[0]
                        or 0
                    )

        prov = None
        if "stage_bus" in tables:
            prow = db.execute(
                "SELECT payload_json FROM stage_bus WHERE stage_code='00' AND key='layer_source_buildings' LIMIT 1"
            ).fetchone()
            if prow and prow[0]:
                prov = safe_json_loads(prow[0], None)

    catalog_info: dict[str, Any] = {}
    if include_catalog:
        try:
            from src.engines.city62_buildings import scan_city62_catalog

            c62 = scan_city62_catalog()
            catalog_info["city62_available"] = bool(c62.get("available") or c62.get("cities"))
            catalog_info["city62_city_count"] = len(c62.get("cities") or [])
        except Exception:
            catalog_info["city62_available"] = False
        try:
            from src.engines.gba_buildings import get_gba_cn_mirror_base_url

            catalog_info["gba_mirror_configured"] = bool(get_gba_cn_mirror_base_url())
        except Exception:
            catalog_info["gba_mirror_configured"] = False

    return {
        "status": "ok" if bldg_count > 0 else "insufficient_data",
        "reason_code": "OK" if bldg_count > 0 else "NO_BUILDINGS_EXTRACTED",
        "workspace_source": source,
        "building_count": bldg_count,
        "with_height_count": with_height,
        "with_floors_count": with_floors,
        "height_coverage_pct": round(with_height / bldg_count * 100.0, 1) if bldg_count > 0 else None,
        "mean_height_m": mean_height_m,
        "historical_building_count": historical_count,
        "provenance": prov,
        "extractors": catalog_info,
        "receipt_id": make_receipt_id("bldg_status"),
    }


def _handle_search_project_materials_summary(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    srv = get_mcp_server(ctx)
    res = srv._tool_search_materials(args)
    return {
        "status": "ok" if res.get("hit_count", 0) > 0 else "insufficient_data",
        "reason_code": "OK" if res.get("hit_count", 0) > 0 else "NO_MATERIAL_HITS",
        **res,
        "receipt_id": make_receipt_id("materials"),
    }


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_PERCEPTION)

    # Exact MCP parity tool #1
    registry.register_tool(
        ToolDef(
            name="get_authorized_project_meta",
            pack_id=PACK_PERCEPTION.pack_id,
            title="读取项目授权元数据",
            description=(
                "Read-only: query authorized project ID, boundary status, table inventory, and read-only policy "
                "(exact Read-Only MCP parity)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_get_authorized_project_meta,
        )
    )

    registry.register_tool(
        ToolDef(
            name="query_site_features",
            pack_id=PACK_PERCEPTION.pack_id,
            title="查询场地矢量要素",
            description="只读查询 workspace.duckdb 中的地块、建筑、道路、用地、POI、红线或绿视率样点属性与空间叠加层。",
            input_schema={
                "type": "object",
                "properties": {
                    "layer": {"type": "string", "enum": _QUERYABLE_LAYERS},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                    "filter_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "include_overlay": {"type": "boolean"},
                },
                "required": ["layer"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_query_site_features,
        )
    )

    registry.register_tool(
        ToolDef(
            name="inspect_site_data_quality",
            pack_id=PACK_PERCEPTION.pack_id,
            title="核查场地数据完整度",
            description="检查项目核心 GIS 图层（红线、地块、建筑、路网、用地、POI、绿视率、句法）的完整度、记录数与来源溯源。",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_site_data_quality,
        )
    )

    registry.register_tool(
        ToolDef(
            name="analyze_terrain_slope",
            pack_id=PACK_PERCEPTION.pack_id,
            title="地形高程与坡度分析",
            description="基于项目 DEM GeoTIFF 计算高程起伏、坡度分位与超坡阈值占比；缺少 DEM 时诚实返回 insufficient_data。",
            input_schema={
                "type": "object",
                "properties": {
                    "dem_path": {"type": "string", "minLength": 1, "maxLength": 240},
                    "slope_threshold_deg": {"type": "number", "minimum": 1.0, "maximum": 60.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_analyze_terrain_slope,
        )
    )

    registry.register_tool(
        ToolDef(
            name="inspect_building_extraction_status",
            pack_id=PACK_PERCEPTION.pack_id,
            title="核查建筑基底与层高提取状态",
            description="统计 workspace.duckdb 建筑数量、层高/层数覆盖率、历史建筑标记及本地建筑数据集提取器可用性。",
            input_schema={
                "type": "object",
                "properties": {
                    "include_catalog": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_building_extraction_status,
        )
    )

    # Exact MCP parity tool #4
    registry.register_tool(
        ToolDef(
            name="search_project_materials_summary",
            pack_id=PACK_PERCEPTION.pack_id,
            title="检索本地项目资料摘要",
            description=(
                "Read-only: search parsed local project-materials.duckdb returning metadata and paragraph/offset "
                "locators (strictly respects ai_status='disconnected'; exact Read-Only MCP parity)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "query": {"type": "string", "minLength": 1, "maxLength": 64},
                    "include_excerpts": {"type": "boolean"},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_search_project_materials_summary,
        )
    )
