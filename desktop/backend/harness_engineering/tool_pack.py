"""L6-C Extension Pack (`pack_terrain_underground_infra`, 7 Schema-Verified Tools).

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.
With all extensions loaded (L5-B + L5-C + L6-A + L6-B + L6-C), catalog reaches 12 packs / 72 tools.

7 Tools (all `additionalProperties: False`):
1. `evaluate_terrain_vertical_grading` (`read_only`, auto)
2. `save_terrain_grading_plan` (`proposal_write`, ask in balanced)
3. `evaluate_underground_space_and_green_discount` (`read_only`, auto)
4. `save_underground_space_study` (`proposal_write`, ask in balanced)
5. `simulate_spatial_sponge_inundation` (`read_only`, auto)
6. `simulate_wind_ventilation_fai` (`read_only`, auto)
7. `audit_municipal_capacity_and_nimby` (`read_only`, auto)

HARD SECURITY INVARIANTS:
- ZERO tool in this pack (or anywhere in `ToolRegistry`) may lock/edit/unlock
  `planning_conditions_ledger` OR mutate `parcel_ownership_registry`.
- `workspace.duckdb` and `project-materials.duckdb` are strictly READ-ONLY.
- All DEM file reads are strictly confined inside `ctx.project_dir` (`allowed_dem_root` / `allowed_root`).
- All mutable grading plans & underground studies persist strictly inside
  `<project_dir>/harness-proposals.duckdb` (`TerrainGradingStore` / `UndergroundSpaceStore`).
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from shapely import force_2d, make_valid
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from desktop.backend.harness_core.tool_packs import (
    is_num,
    make_receipt_id,
    read_layer_features_ro,
    resolve_boundary_meta_ro,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_engineering.municipal_capacity import (
    DEFAULT_FIRE_COVERAGE_MAX_M,
    solve_municipal_capacity_and_nimby,
)
from desktop.backend.harness_engineering.spatial_fields import (
    solve_spatial_sponge_hydrology,
    solve_wind_ventilation_corridor,
)
from desktop.backend.harness_engineering.underground_space import (
    DEFAULT_BASEMENT_SETBACK_M,
    DEFAULT_CORE_MEP_RATIO,
    DEFAULT_GREEN_SHARE_NATURAL,
    DEFAULT_GREEN_SHARE_OVER_SLAB,
    DEFAULT_MAX_BASEMENT_LEVELS,
    DEFAULT_SOIL_COVER_DEPTH_M,
    UNDERGROUND_SPACE_REV,
    UndergroundSpaceStore,
    solve_underground_space,
)
from desktop.backend.harness_engineering.vertical_grading import (
    DEFAULT_COMPACTION_FACTOR,
    DEFAULT_FLOOD_FREEBOARD_M,
    DEFAULT_MAX_RETAINING_WALL_M,
    DEFAULT_ROAD_SAMPLE_STEP_M,
    TerrainGradingStore,
    solve_vertical_grading,
)
from desktop.backend.harness_planning import LEGAL_DISCLAIMER

PACK_TERRAIN_UNDERGROUND_INFRA = ToolPack(
    pack_id="pack_terrain_underground_infra",
    title="竖向土方、地下空间与市政物理场",
    description=(
        "支持 DEM 竖向标高与土方平衡（含防洪标高底线、挡土墙限高、道路纵坡校核及 SceneIR 标高补丁）、"
        "地下车库效率与覆土绿地率折算（严格联动 L6-A 人工锁定绿地率与配建车位下限，含人防与 TOD 连通道校核）、"
        "真空间场 D8 内涝积水热点与多子汇水区 PySWMM5 海绵径流模拟、主导风迎风面积指数（FAI）与 LCP 通风廊道分析，"
        "以及市政给水/污水/电力/北方采暖容量平衡与邻避/消防设施选址校核。"
    ),
    default_loaded_for_modes=(),
)


# ---------------------------------------------------------------------------
# Strict Project-Root DEM Path Guard & Read-Only Workspace Fallbacks
# ---------------------------------------------------------------------------


_DEM_DRIVE_RELATIVE_RE = re.compile(r"^[A-Za-z]:(?![\\/])")


def _resolve_project_dem_path(
    dem_path: Any,
    project_dir: Path | str | None,
) -> tuple[str | None, Path | None]:
    """Confine any DEM path strictly inside `project_dir` (never allowing escape or arbitrary host reads)."""
    if dem_path is None:
        root = Path(project_dir).resolve() if project_dir else None
        return None, root
    if isinstance(dem_path, bool) or not isinstance(dem_path, (str, Path)):
        raise ValueError("INVALID_DEM_PATH: dem_path 必须为有效文件路径字符串。")
    raw = str(dem_path).strip()
    if not raw:
        root = Path(project_dir).resolve() if project_dir else None
        return None, root
    if "\x00" in raw:
        raise ValueError("INVALID_DEM_PATH: dem_path 包含非法空字符。")
    # Reject UNC / Windows device paths / drive-relative paths BEFORE any FS syscall
    if len(raw) >= 2 and raw[0] in ("\\", "/") and raw[1] in ("\\", "/"):
        raise ValueError("DEM_PATH_UNC_FORBIDDEN: 禁止读取 UNC 网络共享或 Windows 设备路径 DEM。")
    if _DEM_DRIVE_RELATIVE_RE.match(raw):
        raise ValueError("DEM_PATH_DRIVE_RELATIVE_FORBIDDEN: 禁止使用驱动器相对路径 DEM。")
    p = Path(raw)
    if (bool(p.drive) or bool(p.root)) and not p.is_absolute():
        raise ValueError("DEM_PATH_DRIVE_RELATIVE_FORBIDDEN: 禁止使用驱动器相对路径 DEM。")
    if ".." in p.parts:
        raise ValueError("DEM_PATH_TRAVERSAL: DEM 文件路径不允许包含上级跳转（..）。")
    if not project_dir:
        raise ValueError("DEM_PATH_TRAVERSAL: 未绑定项目根目录，禁止读取外部 DEM 文件。")
    root = Path(project_dir).resolve()
    if not p.is_absolute():
        return str(root / p), root
    return raw, root


def _read_workspace_parcel_boundary_ro(ctx: ToolContext) -> dict[str, Any] | None:
    """Read unified site boundary (or plots union fallback) strictly read-only from `workspace.duckdb`."""
    for table_name in ("boundary", "plots"):
        feats, _ = read_layer_features_ro(ctx, table_name, limit=200)
        polys = []
        for f in feats:
            geom = f.get("geometry")
            if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            try:
                g = force_2d(shape(geom))
                if not g.is_valid:
                    g = make_valid(g)
                if not g.is_empty and float(g.area) > 0.0:
                    polys.append(g)
            except Exception:
                continue
        if polys:
            merged = unary_union(polys) if len(polys) > 1 else polys[0]
            if not merged.is_empty:
                return mapping(merged)
    return None


def _read_workspace_buildings_ro(
    ctx: ToolContext,
    *,
    require_height: bool = False,
    limit: int = 300,
) -> list[dict[str, Any]]:
    """Read existing building footprints strictly read-only from `workspace.duckdb`."""
    feats, _ = read_layer_features_ro(ctx, "buildings", limit=limit)
    out: list[dict[str, Any]] = []
    for idx, f in enumerate(feats):
        geom = f.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        raw_id = str(f.get("id") or "").strip()
        bid = raw_id if raw_id.startswith("ws_bldg_") else (f"ws_bldg_{raw_id}" if raw_id else f"ws_bldg_{idx + 1}")
        props = f.get("properties") or {}
        h_raw = props.get("height_m") if props.get("height_m") is not None else props.get("height")
        fl_raw = props.get("floors") if props.get("floors") is not None else props.get("floor")

        height_m: float | None = None
        if is_num(h_raw) and float(h_raw) > 0.0:
            height_m = round(float(h_raw), 3)
        elif is_num(fl_raw) and float(fl_raw) > 0.0:
            height_m = round(float(fl_raw) * 3.0, 3)

        if require_height and height_m is None:
            continue

        rec: dict[str, Any] = {
            "id": bid,
            "name": str(props.get("name") or f"现状建筑 {raw_id or idx + 1}"),
            "geometry": geom,
        }
        if height_m is not None:
            rec["height_m"] = height_m
        if is_num(fl_raw) and float(fl_raw) > 0.0:
            rec["floors"] = int(round(float(fl_raw)))
        out.append(rec)
    return out


def _read_workspace_roads_ro(ctx: ToolContext, *, limit: int = 300) -> list[dict[str, Any]]:
    """Read road centerlines strictly read-only from `workspace.duckdb`."""
    feats, _ = read_layer_features_ro(ctx, "roads", limit=limit)
    out: list[dict[str, Any]] = []
    for idx, f in enumerate(feats):
        geom = f.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") not in ("LineString", "MultiLineString"):
            continue
        raw_id = str(f.get("id") or "").strip()
        rid = raw_id if raw_id.startswith("road_") else (f"road_{raw_id}" if raw_id else f"road_{idx + 1}")
        props = f.get("properties") or {}
        road_cls = props.get("level")
        if road_cls is None or str(road_cls).strip() == "":
            road_cls = props.get("fclass") or props.get("road_type")
        rec: dict[str, Any] = {
            "id": rid,
            "name": str(props.get("name") or rid),
            "geometry": geom,
        }
        if road_cls is not None and str(road_cls).strip():
            rec["road_class"] = road_cls
        out.append(rec)
    return out


def _read_workspace_parcels_ro(ctx: ToolContext, *, limit: int = 200) -> list[dict[str, Any]]:
    """Read plot polygons (fallback to boundary) strictly read-only from `workspace.duckdb`."""
    for table_name, prefix in (("plots", "plot"), ("boundary", "boundary")):
        feats, _ = read_layer_features_ro(ctx, table_name, limit=limit)
        out: list[dict[str, Any]] = []
        for idx, f in enumerate(feats):
            geom = f.get("geometry")
            if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            raw_id = str(f.get("id") or "").strip()
            pid = raw_id if raw_id.startswith(f"{prefix}_") else (f"{prefix}_{raw_id}" if raw_id else f"{prefix}_{idx + 1}")
            props = f.get("properties") or {}
            out.append({
                "id": pid,
                "name": str(props.get("name") or pid),
                "geometry": geom,
            })
        if out:
            return out
    return []


def _has_fire_station(facilities: Any) -> bool:
    if not isinstance(facilities, (list, tuple)):
        return False
    for item in facilities:
        if not isinstance(item, dict):
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        kind = str(item.get("kind") or props.get("kind") or "").strip().lower()
        if kind == "fire_station":
            return True
    return False


# ---------------------------------------------------------------------------
# Deterministic Solver Runners & 7 Tool Handlers
# ---------------------------------------------------------------------------


def _run_vertical_grading_from_args(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    parcel = args.get("parcel_boundary")
    if parcel is None:
        parcel = _read_workspace_parcel_boundary_ro(ctx)
    pads = args.get("pads")
    if pads is None:
        pads = _read_workspace_buildings_ro(ctx, require_height=False)
    roads = args.get("roads")
    if roads is None:
        roads = _read_workspace_roads_ro(ctx)

    dem_path_str, allowed_root = _resolve_project_dem_path(args.get("dem_path"), ctx.project_dir)

    return solve_vertical_grading(
        parcel,
        pads=pads,
        roads=roads,
        dem_path=dem_path_str,
        elevation_points=args.get("elevation_points"),
        dem_grid=args.get("dem_grid"),
        design_flood_level_m=args.get("design_flood_level_m"),
        flood_freeboard_m=(
            DEFAULT_FLOOD_FREEBOARD_M
            if args.get("flood_freeboard_m") is None
            else float(args["flood_freeboard_m"])
        ),
        compaction_factor=(
            DEFAULT_COMPACTION_FACTOR
            if args.get("compaction_factor") is None
            else float(args["compaction_factor"])
        ),
        max_retaining_wall_m=(
            DEFAULT_MAX_RETAINING_WALL_M
            if args.get("max_retaining_wall_m") is None
            else float(args["max_retaining_wall_m"])
        ),
        road_sample_step_m=(
            DEFAULT_ROAD_SAMPLE_STEP_M
            if args.get("road_sample_step_m") is None
            else float(args["road_sample_step_m"])
        ),
        grid_cell_size_m=args.get("grid_cell_size_m"),
        analysis_crs=args.get("analysis_crs") or "auto",
        allowed_dem_root=allowed_root,
    )


def _handle_evaluate_terrain_vertical_grading(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_vertical_grading_from_args(ctx, args)
    return {**res, "receipt_id": make_receipt_id("vert_grade")}


def _handle_save_terrain_grading_plan(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_vertical_grading_from_args(ctx, args)
    if res.get("status") == "insufficient_data":
        return {
            **res,
            "plan_id": None,
            "persisted": False,
            "receipt_id": make_receipt_id("tgp_insuff"),
        }

    result_to_save = dict(res)
    if args.get("include_scene_ir_patch") is False:
        result_to_save["scene_ir_elevation_patch"] = {}

    boundary_revision, project_version = resolve_boundary_meta_ro(ctx)
    saved = TerrainGradingStore(ctx.project_dir, ctx.project_id).save_plan(
        request_payload=dict(args),
        result=result_to_save,
        plan_id=args.get("plan_id"),
        title=args.get("title"),
        boundary_revision=boundary_revision,
        project_version=project_version,
        note=args.get("note"),
    )
    return {
        **res,
        "plan_id": saved["plan_id"],
        "title": saved["title"],
        "persisted": True,
        "scene_ir_elevation_patch": saved["scene_ir_elevation_patch"],
        "result_digest": saved["result_digest"],
        "created_at": saved["created_at"],
        "receipt_id": saved["plan_id"],
    }


def _run_underground_space_from_args(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    parcel = args.get("parcel_boundary")
    if parcel is None:
        parcel = _read_workspace_parcel_boundary_ro(ctx)
    if parcel is None:
        return {
            "operator_rev": UNDERGROUND_SPACE_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "overall_status": "insufficient_data",
            "reason_code": "MISSING_PARCEL_BOUNDARY",
            "missing_inputs": ["parcel_boundary"],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    buildings = args.get("building_footprints")
    if buildings is None:
        buildings = _read_workspace_buildings_ro(ctx, require_height=False)

    return solve_underground_space(
        parcel,
        buildings,
        total_gfa_m2=args.get("total_gfa_m2"),
        required_parking_spaces=args.get("required_parking_spaces"),
        parking_per_100m2=args.get("parking_per_100m2"),
        basement_setback_m=(
            DEFAULT_BASEMENT_SETBACK_M
            if args.get("basement_setback_m") is None
            else float(args["basement_setback_m"])
        ),
        basement_footprint=args.get("basement_footprint"),
        protected_heritage_locks=args.get("protected_heritage_locks"),
        water_blueline=args.get("water_blueline"),
        core_mep_ratio=(
            DEFAULT_CORE_MEP_RATIO
            if args.get("core_mep_ratio") is None
            else float(args["core_mep_ratio"])
        ),
        max_basement_levels=(
            DEFAULT_MAX_BASEMENT_LEVELS
            if args.get("max_basement_levels") is None
            else int(args["max_basement_levels"])
        ),
        soil_cover_depth_m=(
            DEFAULT_SOIL_COVER_DEPTH_M
            if args.get("soil_cover_depth_m") is None
            else float(args["soil_cover_depth_m"])
        ),
        soil_cover_credit_table=args.get("soil_cover_credit_table"),
        green_share_natural=(
            DEFAULT_GREEN_SHARE_NATURAL
            if args.get("green_share_natural") is None
            else float(args["green_share_natural"])
        ),
        green_share_over_slab=(
            DEFAULT_GREEN_SHARE_OVER_SLAB
            if args.get("green_share_over_slab") is None
            else float(args["green_share_over_slab"])
        ),
        min_green_ratio_pct=args.get("min_green_ratio_pct"),
        civil_defense_ratio_pct=args.get("civil_defense_ratio_pct"),
        tod_concourse=args.get("tod_concourse"),
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        analysis_crs=args.get("analysis_crs") or "auto",
    )


def _handle_evaluate_underground_space_and_green_discount(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_underground_space_from_args(ctx, args)
    return {**res, "receipt_id": make_receipt_id("ug_space")}


def _handle_save_underground_space_study(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_underground_space_from_args(ctx, args)
    if res.get("status") == "insufficient_data":
        return {
            **res,
            "study_id": None,
            "persisted": False,
            "receipt_id": make_receipt_id("ugs_insuff"),
        }

    boundary_revision, project_version = resolve_boundary_meta_ro(ctx)
    saved = UndergroundSpaceStore(ctx.project_dir, ctx.project_id).save_study(
        request_payload=dict(args),
        result=res,
        study_id=args.get("study_id"),
        title=args.get("title"),
        boundary_revision=boundary_revision,
        project_version=project_version,
        note=args.get("note"),
    )
    return {
        **res,
        "study_id": saved["study_id"],
        "title": saved["title"],
        "persisted": True,
        "result_digest": saved["result_digest"],
        "created_at": saved["created_at"],
        "receipt_id": saved["study_id"],
    }


def _handle_simulate_spatial_sponge_inundation(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    parcel = args.get("parcel_boundary")
    if parcel is None:
        parcel = _read_workspace_parcel_boundary_ro(ctx)
    buildings = args.get("buildings")
    if buildings is None:
        buildings = _read_workspace_buildings_ro(ctx, require_height=False)
    roads = args.get("roads")
    if roads is None:
        roads = _read_workspace_roads_ro(ctx)

    dem_path_str, allowed_root = _resolve_project_dem_path(args.get("dem_path"), ctx.project_dir)

    res = solve_spatial_sponge_hydrology(
        parcel,
        buildings=buildings,
        roads=roads,
        dem_path=dem_path_str,
        elevation_points=args.get("elevation_points"),
        dem_grid=args.get("dem_grid"),
        subcatchments=args.get("subcatchments"),
        lid_ratios=args.get("lid_ratios"),
        design_storm_mm=80.0 if args.get("design_storm_mm") is None else float(args["design_storm_mm"]),
        storm_duration_hr=2.0 if args.get("storm_duration_hr") is None else float(args["storm_duration_hr"]),
        target_control_rate_pct=(
            75.0 if args.get("target_control_rate_pct") is None else float(args["target_control_rate_pct"])
        ),
        analysis_crs=args.get("analysis_crs") or "auto",
        allowed_root=allowed_root,
    )
    return {**res, "receipt_id": make_receipt_id("sponge_sim")}


def _handle_simulate_wind_ventilation_fai(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    parcel = args.get("parcel_boundary")
    if parcel is None:
        parcel = _read_workspace_parcel_boundary_ro(ctx)
    buildings = args.get("buildings")
    if buildings is None:
        buildings = _read_workspace_buildings_ro(ctx, require_height=True)

    res = solve_wind_ventilation_corridor(
        buildings,
        parcel_boundary=parcel,
        wind_rose=args.get("wind_rose"),
        prevailing_wind_dir_deg=args.get("prevailing_wind_dir_deg"),
        cell_size_m=50.0 if args.get("cell_size_m") is None else float(args["cell_size_m"]),
        analysis_crs=args.get("analysis_crs") or "auto",
    )
    return {**res, "receipt_id": make_receipt_id("wind_fai")}


def _handle_audit_municipal_capacity_and_nimby(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    facilities = args.get("facilities")
    parcels = args.get("parcels")
    if parcels is None and _has_fire_station(facilities):
        parcels = _read_workspace_parcels_ro(ctx)

    res = solve_municipal_capacity_and_nimby(
        args.get("program_gfa_m2"),
        climate_zone=args.get("climate_zone"),
        include_heating=args.get("include_heating"),
        available_capacities=args.get("available_capacities"),
        simultaneity_factor=0.75 if args.get("simultaneity_factor") is None else float(args["simultaneity_factor"]),
        facilities=facilities,
        receptors=args.get("receptors"),
        parcels=parcels,
        fire_coverage_max_m=(
            DEFAULT_FIRE_COVERAGE_MAX_M
            if args.get("fire_coverage_max_m") is None
            else float(args["fire_coverage_max_m"])
        ),
        analysis_crs=args.get("analysis_crs") or "auto",
    )
    return {**res, "receipt_id": make_receipt_id("muni_cap")}


# ---------------------------------------------------------------------------
# Strict JSON Schemas (`additionalProperties: False`) & Registration
# ---------------------------------------------------------------------------

_VERTICAL_GRADING_PROPERTIES: dict[str, Any] = {
    "parcel_boundary": {"type": ["object", "null"]},
    "pads": {"type": ["array", "null"], "items": {"type": "object"}, "maxItems": 500},
    "roads": {"type": ["array", "null"], "items": {"type": "object"}, "maxItems": 500},
    "dem_path": {"type": ["string", "null"], "minLength": 1, "maxLength": 512},
    "elevation_points": {"type": ["array", "object", "null"]},
    "dem_grid": {"type": ["object", "null"]},
    "design_flood_level_m": {"type": ["number", "null"], "minimum": -500.0, "maximum": 9000.0},
    "flood_freeboard_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 20.0},
    "compaction_factor": {"type": ["number", "null"], "minimum": 0.5, "maximum": 2.0},
    "max_retaining_wall_m": {"type": ["number", "null"], "minimum": 0.1, "maximum": 50.0},
    "road_sample_step_m": {"type": ["number", "null"], "minimum": 1.0, "maximum": 200.0},
    "grid_cell_size_m": {"type": ["number", "null"], "minimum": 0.25, "maximum": 500.0},
    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
}

_UNDERGROUND_SPACE_PROPERTIES: dict[str, Any] = {
    "parcel_boundary": {"type": ["object", "null"]},
    "building_footprints": {"type": ["array", "object", "null"]},
    "total_gfa_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000000.0},
    "required_parking_spaces": {"type": ["number", "null"], "minimum": 0.0, "maximum": 10000000.0},
    "parking_per_100m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 50.0},
    "basement_setback_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
    "basement_footprint": {"type": ["object", "array", "null"]},
    "protected_heritage_locks": {"type": ["array", "object", "null"]},
    "water_blueline": {"type": ["array", "object", "null"]},
    "core_mep_ratio": {"type": ["number", "null"], "minimum": 0.0, "maximum": 0.8},
    "max_basement_levels": {"type": ["integer", "null"], "minimum": 1, "maximum": 4},
    "soil_cover_depth_m": {"type": ["number", "null"], "minimum": 0.0, "maximum": 30.0},
    "soil_cover_credit_table": {"type": ["array", "null"], "maxItems": 20},
    "green_share_natural": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
    "green_share_over_slab": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
    "min_green_ratio_pct": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
    "civil_defense_ratio_pct": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
    "tod_concourse": {"type": ["object", "null"]},
    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
}


def register(registry: ToolRegistry) -> None:
    """Register `pack_terrain_underground_infra` with EXACTLY 7 schema-verified tools."""
    registry.register_pack(PACK_TERRAIN_UNDERGROUND_INFRA)

    registry.register_tool(
        ToolDef(
            name="evaluate_terrain_vertical_grading",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="DEM 竖向标高、土方平衡与道路纵坡评估",
            description=(
                "基于项目目录内 GeoTIFF DEM 或实测高程点计算 Horn 3x3 坡度、防洪安全底线约束下的"
                "平衡台地标高、挖填土方量、挡土墙高度限值与分级道路纵坡校核（缺失地形诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": dict(_VERTICAL_GRADING_PROPERTIES),
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_terrain_vertical_grading,
        )
    )

    registry.register_tool(
        ToolDef(
            name="save_terrain_grading_plan",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="保存经核验的竖向标高与土方平衡方案（提案写入）",
            description=(
                "服务端重新确定性求解 DEM 竖向标高与土方平衡，并将经核验的竖向方案及可选 ground_z_m "
                "SceneIR 标高补丁持久化写入 harness-proposals.duckdb 的 terrain_grading_plans 表（平衡模式下须经人工确认）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    **_VERTICAL_GRADING_PROPERTIES,
                    "plan_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "note": {"type": "string", "maxLength": 500},
                    "include_scene_ir_patch": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_save_terrain_grading_plan,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_underground_space_and_green_discount",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="地下车库效率、覆土绿地折算与人防/TOD 评估",
            description=(
                "核算地下室净包络、狭长柱网折损、B1-B4 层数上限、覆土深度绿地率折算（自动继承并严格执行 L6-A "
                "人工锁定的最低绿地率与配建车位标准），以及人防配建面积与 TOD 地下连通道宽度净高校核。"
            ),
            input_schema={
                "type": "object",
                "properties": dict(_UNDERGROUND_SPACE_PROPERTIES),
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_underground_space_and_green_discount,
        )
    )

    registry.register_tool(
        ToolDef(
            name="save_underground_space_study",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="保存经核验的地下空间与覆土绿地研究（提案写入）",
            description=(
                "服务端重新运行地下车库效率、覆土绿地折算与人防/TOD 校核后，将经核验结果持久化写入 "
                "harness-proposals.duckdb 的 underground_space_studies 表（平衡模式下须经人工确认）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    **_UNDERGROUND_SPACE_PROPERTIES,
                    "study_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "note": {"type": "string", "maxLength": 500},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_save_underground_space_study,
        )
    )

    registry.register_tool(
        ToolDef(
            name="simulate_spatial_sponge_inundation",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="真空间场 D8 内涝积水热点与多子汇水区海绵径流模拟",
            description=(
                "基于项目目录内 DEM/高程点执行 D8 汇流与 Priority-Flood 洼地积水热点识别，"
                "并构建多子汇水区 PySWMM5（含确定性 SCS-CN 回退）暴雨径流模型，核算年径流总量控制率、洪峰流量与调蓄容积。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_boundary": {"type": ["object", "null"]},
                    "buildings": {"type": ["array", "object", "null"]},
                    "roads": {"type": ["array", "object", "null"]},
                    "dem_path": {"type": ["string", "null"], "minLength": 1, "maxLength": 512},
                    "elevation_points": {"type": ["array", "object", "null"]},
                    "dem_grid": {"type": ["object", "null"]},
                    "subcatchments": {"type": ["array", "object", "null"]},
                    "lid_ratios": {"type": ["object", "null"]},
                    "design_storm_mm": {"type": ["number", "null"], "minimum": 1.0, "maximum": 1000.0},
                    "storm_duration_hr": {"type": ["number", "null"], "minimum": 0.25, "maximum": 72.0},
                    "target_control_rate_pct": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_simulate_spatial_sponge_inundation,
        )
    )

    registry.register_tool(
        ToolDef(
            name="simulate_wind_ventilation_fai",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="主导风迎风面积指数（FAI）与最小阻力通风廊道模拟",
            description=(
                "依据 QX/T 437-2018 按给定风玫瑰或主导风向计算等比米制网格迎风面积指数（λ_F），"
                "识别滞风阻挡建筑并通过 Dijkstra 最小阻力路径（LCP）提取主次通风廊道（缺失风玫瑰诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_boundary": {"type": ["object", "null"]},
                    "buildings": {"type": ["array", "object", "null"]},
                    "wind_rose": {"type": ["array", "null"], "items": {"type": "object"}, "maxItems": 72},
                    "prevailing_wind_dir_deg": {"type": ["number", "null"], "minimum": -360.0, "maximum": 720.0},
                    "cell_size_m": {"type": ["number", "null"], "minimum": 5.0, "maximum": 500.0},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_simulate_wind_ventilation_fai,
        )
    )

    registry.register_tool(
        ToolDef(
            name="audit_municipal_capacity_and_nimby",
            pack_id=PACK_TERRAIN_UNDERGROUND_INFRA.pack_id,
            title="市政管网容量平衡与邻避/消防设施选址校核",
            description=(
                "依据 GB 50282 / GB 50014 / GB/T 50293 / CJJ/T 34 核算给水、污水、电力及北方严寒寒冷区采暖热负荷，"
                "对比上位管网余量（未提供余量时诚实标记 insufficient_data），并校核变电站/垃圾转运站/污水泵站邻避间距与消防站 2500m 覆盖半径。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "program_gfa_m2": {"type": ["object", "null"]},
                    "climate_zone": {"type": ["string", "null"], "minLength": 1, "maxLength": 16},
                    "include_heating": {"type": ["boolean", "null"]},
                    "available_capacities": {"type": ["object", "null"]},
                    "simultaneity_factor": {"type": ["number", "null"], "minimum": 0.1, "maximum": 1.0},
                    "facilities": {"type": ["array", "null"], "items": {"type": "object"}, "maxItems": 200},
                    "receptors": {"type": ["array", "null"], "items": {"type": "object"}, "maxItems": 500},
                    "parcels": {"type": ["array", "object", "null"]},
                    "fire_coverage_max_m": {"type": ["number", "null"], "minimum": 1.0, "maximum": 50000.0},
                    "analysis_crs": {"type": ["string", "null"], "minLength": 2, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_audit_municipal_capacity_and_nimby,
        )
    )
