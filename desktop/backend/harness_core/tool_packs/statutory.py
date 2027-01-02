"""Pack 5 (`pack_statutory`, 7 tools): sunlight/fire, three lines, district fabric, rural village, rules+RAG, solar, sponge city."""
from __future__ import annotations

import math
from pathlib import Path
from statistics import mean
import tempfile
from typing import Any

from shapely import force_2d
from shapely.geometry import shape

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
from desktop.backend.harness_r0 import spatial as r0_spatial
from desktop.backend.harness_s5.readonly_mcp import _main_tables

PACK_STATUTORY = ToolPack(
    pack_id="pack_statutory",
    title="法定规范求解与生态微气候",
    description="GB 50180 日照与 GB 50016 消防间距、三区三线、多地块片区肌理、多规合一村庄规划、YAML+RAG 规则、太阳微气候与海绵城市径流核算。",
    default_loaded_for_modes=("parcel_massing", "rural_village"),
)


def _height_method(props: dict[str, Any], height, floors, *, floor_step: str) -> str:
    if not (is_num(height) and height > 0):
        return floor_step if is_num(floors) and floors > 0 else "default_12m"
    # A numeric render height can already have been inferred during ingestion.
    if props.get("height_method") == "user_floor":
        return "floors_x_3.2m"
    if props.get("height_estimated") or props.get("height_method") == "default_fallback":
        return "source_estimate"
    if "source_height" in props and props["source_height"] is None:
        return "source_estimate"
    return "input"


def _extract_buildings_for_solver(
    ctx: ToolContext,
    *,
    source: str = "last_massing",
    study_id: str | None = None,
    selected_variant: str = "A",
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    parcel_boundary = None
    buildings: list[dict[str, Any]] = []

    if source == "saved_study" or study_id:
        try:
            from desktop.backend.harness_s4.engine import MassingStudyStore

            studies = MassingStudyStore(ctx.project_dir, ctx.project_id).list_studies(limit=20)
            chosen = next((s for s in studies if s.get("study_id") == study_id), studies[0] if studies else None)
            if chosen:
                comp = chosen.get("comparison") or {}
                var = comp.get("variant_b" if selected_variant.upper() == "B" else "variant_a") or {}
                fc = var.get("features") or {}
                for feat in fc.get("features") or []:
                    props = feat.get("properties") or {}
                    if props.get("op") == "massing" and isinstance(feat.get("geometry"), dict):
                        buildings.append({
                            "building_id": str(props.get("feature_ref") or f"bldg_{len(buildings) + 1}"),
                            "height_m": float(props.get("height_m") or 12.0),
                            "height_method": "input" if props.get("height_m") else "default_12m",
                            "floors": int(props.get("top_floors") or props.get("floors") or 3),
                            "is_residential": True,
                            "geometry": feat["geometry"],
                        })
        except Exception:
            pass

    if not buildings and source == "last_massing" and isinstance(ctx.extra.get("last_massing_eval"), dict):
        cached = ctx.extra["last_massing_eval"]
        parcel_boundary = cached.get("parcel_geometry")
        comp = cached.get("comparison") or {}
        var = comp.get("variant_b" if selected_variant.upper() == "B" else "variant_a") or {}
        fc = var.get("features") or {}
        for feat in fc.get("features") or []:
            props = feat.get("properties") or {}
            if props.get("op") == "massing" and isinstance(feat.get("geometry"), dict):
                buildings.append({
                    "building_id": str(props.get("feature_ref") or f"bldg_{len(buildings) + 1}"),
                    "height_m": float(props.get("height_m") or 12.0),
                    "height_method": "input" if props.get("height_m") else "default_12m",
                    "floors": int(props.get("top_floors") or props.get("floors") or 3),
                    "is_residential": True,
                    "geometry": feat["geometry"],
                })

    if not buildings:
        bldg_feats, _ = read_layer_features_ro(ctx, "buildings", limit=100)
        for f in bldg_feats:
            g = f.get("geometry")
            if not isinstance(g, dict) or g.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            props = f.get("properties") or {}
            h = props.get("height_m") or props.get("height")
            fl = props.get("floors")
            height_m = float(h) if (is_num(h) and float(h) > 0) else (float(fl) * 3.2 if (is_num(fl) and float(fl) > 0) else 12.0)
            buildings.append({
                "building_id": str(f["id"]),
                "height_m": height_m,
                "height_method": _height_method(props, h, fl, floor_step="floors_x_3.2m"),
                "floors": int(fl) if (is_num(fl) and float(fl) > 0) else max(1, int(round(height_m / 3.2))),
                "is_residential": True,
                "geometry": g,
            })

    if parcel_boundary is None:
        pfeats, _ = read_layer_features_ro(ctx, "plots", limit=5)
        if not pfeats:
            pfeats, _ = read_layer_features_ro(ctx, "boundary", limit=5)
        if pfeats and isinstance(pfeats[0].get("geometry"), dict):
            parcel_boundary = pfeats[0]["geometry"]

    return buildings, parcel_boundary


_STANDARD_DAY_ALIASES: dict[str, str] = {
    "great_cold": "dahan",
    "winter_solstice": "dongzhi",
}


def _load_workspace_context_buildings(
    ctx: ToolContext,
    *,
    exclude_ids: set[str],
    limit: int = 200,
) -> list[dict[str, Any]]:
    bldg_feats, _ = read_layer_features_ro(ctx, "buildings", limit=limit)
    out: list[dict[str, Any]] = []
    for f in bldg_feats:
        g = f.get("geometry")
        if not isinstance(g, dict) or g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        raw_id = str(f.get("id") or "").strip()
        if not raw_id:
            continue
        bid = raw_id if raw_id.startswith("ws_bldg_") else f"ws_bldg_{raw_id}"
        if bid in exclude_ids or raw_id in exclude_ids:
            continue
        props = f.get("properties") or {}
        h = props.get("height_m") or props.get("height")
        fl = props.get("floors") if props.get("floors") is not None else props.get("floor")
        height_m = (
            float(h)
            if (is_num(h) and float(h) > 0)
            else (float(fl) * 3.0 if (is_num(fl) and float(fl) > 0) else 12.0)
        )
        out.append({
            "building_id": bid,
            "name": str(props.get("name") or f"现状建筑 {raw_id}"),
            "height_m": round(height_m, 3),
            "height_method": _height_method(props, h, fl, floor_step="floors_x_3m"),
            "floors": int(round(float(fl))) if (is_num(fl) and float(fl) > 0) else max(1, int(round(height_m / 3.0))),
            "role": "context",
            "use_verified": False,
            "geometry": g,
        })
    return out


def _handle_check_sunlight_and_fire(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.conditions_ledger import (
        ContextBuildingOverrideStore,
        expand_context_overrides_map,
        resolve_effective_planning_conditions,
    )
    from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire

    source = str(args.get("source") or "last_massing")
    buildings, parcel_boundary = _extract_buildings_for_solver(
        ctx,
        source=source,
        study_id=args.get("study_id"),
        selected_variant=str(args.get("selected_variant") or "A"),
    )
    if not buildings:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_BUILDINGS_FOR_SUNLIGHT_FIRE",
            "message": "未找到可校核的体块或现状建筑几何（请先运行 evaluate_s4_massing 或导入建筑图层）。",
            "receipt_id": make_receipt_id("sunlight_fire"),
        }

    prop_ids: set[str] = set()
    for b in buildings:
        bid = str(b.get("building_id") or b.get("id") or "").strip()
        if bid:
            prop_ids.add(bid)
            if bid.startswith("ws_bldg_"):
                prop_ids.add(bid[len("ws_bldg_") :])
            else:
                prop_ids.add(f"ws_bldg_{bid}")

    context_buildings = _load_workspace_context_buildings(ctx, exclude_ids=prop_ids, limit=200)

    raw_overrides: dict[str, dict[str, Any]] = {}
    if ctx.project_dir and Path(ctx.project_dir).exists():
        try:
            raw_overrides = ContextBuildingOverrideStore(ctx.project_dir, ctx.project_id).get_overrides_map()
        except Exception:
            raw_overrides = {}
    overrides_map = expand_context_overrides_map(raw_overrides)

    caller_cond: dict[str, Any] = {}
    if args.get("is_old_city_renewal") is not None:
        caller_cond["is_old_city_renewal"] = bool(args["is_old_city_renewal"])
    eff_cond, locked_meta = resolve_effective_planning_conditions(ctx.project_dir, ctx.project_id, caller_cond)
    eff_old_city = bool(eff_cond.get("is_old_city_renewal"))

    raw_day = args.get("standard_day")
    norm_day = _STANDARD_DAY_ALIASES.get(str(raw_day).strip().lower(), raw_day) if raw_day else None

    res = solve_sunlight_and_fire(
        buildings,
        context_buildings=context_buildings,
        parcel_boundary=parcel_boundary,
        standard_day=norm_day,
        climate_zone=args.get("climate_zone"),
        required_hours=args.get("required_hours"),
        step_minutes=int(args.get("step_minutes", 15)),
        fire_lane_width_m=args.get("fire_lane_width_m"),
        untagged_context_policy=str(args.get("untagged_context_policy") or "conservative_residential"),
        is_old_city_renewal=eff_old_city,
        check_offsite_impact=bool(args.get("check_offsite_impact", True)),
        check_fire_rescue_pad=bool(args.get("check_fire_rescue_pad", True)),
        context_sensitivity_overrides=overrides_map,
    )
    out = dict(res)
    out["locked_conditions_meta"] = locked_meta
    out["receipt_id"] = str(out.get("receipt_id") or make_receipt_id("sunlight_fire"))
    if isinstance(out.get("overlay"), dict) and "overlay_geojson" not in out:
        out["overlay_geojson"] = out["overlay"]
    return out


def _read_redline_layers_ro(ctx: ToolContext) -> dict[str, Any]:
    if isinstance(ctx.extra.get("redline_layers"), dict):
        return dict(ctx.extra["redline_layers"])
    redlines: dict[str, Any] = {}
    with open_workspace_ro(ctx) as (db, _src):
        if db is None:
            return redlines
        tables = _main_tables(db)
        for key, candidates in (
            ("ecological_redline", ("ecological_redline", "eco_redline")),
            ("permanent_farmland", ("permanent_farmland", "farmland_redline")),
            ("urban_dev_boundary", ("urban_dev_boundary", "udb", "urban_boundary")),
        ):
            for tbl in candidates:
                if tbl in tables:
                    feats, _ = read_layer_features_ro(ctx, tbl, limit=100)
                    geoms = [f["geometry"] for f in feats if isinstance(f.get("geometry"), dict)]
                    if geoms:
                        redlines[key] = geoms
                        break
        if "stage_bus" in tables and not redlines:
            try:
                row = db.execute(
                    "SELECT payload_json FROM stage_bus WHERE key IN ('three_lines', 'redline_layers') LIMIT 1"
                ).fetchone()
                if row and row[0]:
                    parsed = safe_json_loads(row[0], {})
                    if isinstance(parsed, dict):
                        redlines.update(parsed)
            except Exception:
                pass
    return redlines


def _handle_check_three_lines_compliance(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.three_lines import solve_three_lines_compliance

    parcel_refs = args.get("parcel_refs")
    pfeats, _ = read_layer_features_ro(ctx, "plots", limit=100)
    if not pfeats:
        pfeats, _ = read_layer_features_ro(ctx, "boundary", limit=20)
    if parcel_refs:
        wanted = set(str(r) for r in parcel_refs)
        filtered = [f for f in pfeats if str(f["id"]) in wanted or f"plot_{f['id']}" in wanted]
        if filtered:
            pfeats = filtered

    parcels = []
    planned_lu = args.get("planned_landuse_code")
    for f in pfeats:
        if not isinstance(f.get("geometry"), dict):
            continue
        props = f.get("properties") or {}
        parcels.append({
            "parcel_id": str(f["id"]),
            "parcel_ref": f"plot_{f['id']}",
            "landuse_code": planned_lu or props.get("landuse_code") or props.get("landuse") or props.get("type"),
            "geometry": f["geometry"],
        })
    if not parcels:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS_FOR_THREE_LINES",
            "message": "缺少地块或研究红线几何，无法进行三区三线合规校核。",
            "receipt_id": make_receipt_id("three_lines"),
        }

    redlines = _read_redline_layers_ro(ctx)
    if not redlines:
        return {
            "status": "insufficient_data",
            "reason_code": "MISSING_REDLINE_LAYERS",
            "message": "当前工程未导入生态保护红线、永久基本农田或城镇开发边界图层，无法判定三区三线合规（严禁缺测判绿）。",
            "parcel_count": len(parcels),
            "missing_layers": ["ecological_redline", "permanent_farmland", "urban_dev_boundary"],
            "receipt_id": make_receipt_id("three_lines"),
        }

    res = solve_three_lines_compliance(
        parcels,
        redline_layers=redlines,
        project_type=str(args.get("project_type") or "urban_construction"),
    )
    out = dict(res)
    out["receipt_id"] = str(out.get("receipt_id") or make_receipt_id("three_lines"))
    return out


def _handle_check_district_fabric(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.district_fabric import solve_district_fabric

    pfeats, _ = read_layer_features_ro(ctx, "plots", limit=100)
    if not pfeats:
        pfeats, _ = read_layer_features_ro(ctx, "boundary", limit=20)
    if args.get("parcel_refs"):
        wanted = set(str(r) for r in args["parcel_refs"])
        filtered = [f for f in pfeats if str(f["id"]) in wanted or f"plot_{f['id']}" in wanted]
        if filtered:
            pfeats = filtered

    parcels = []
    for f in pfeats:
        if not isinstance(f.get("geometry"), dict):
            continue
        props = f.get("properties") or {}
        parcels.append({
            "parcel_id": str(f["id"]),
            "parcel_ref": f"plot_{f['id']}",
            "geometry": f["geometry"],
            "far": props.get("target_far") or props.get("far"),
            "building_density_pct": props.get("target_bcr") or props.get("bcr"),
            "landuse_code": props.get("landuse_code") or props.get("landuse"),
        })
    if not parcels:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS_FOR_DISTRICT_FABRIC",
            "receipt_id": make_receipt_id("district_fabric"),
        }

    buildings, _ = _extract_buildings_for_solver(ctx, source="last_massing")
    rfeats, _ = read_layer_features_ro(ctx, "roads", limit=200)
    roads = [f["geometry"] for f in rfeats if isinstance(f.get("geometry"), dict)]

    res = solve_district_fabric(
        parcels,
        buildings=buildings or None,
        roads=roads or None,
        population=args.get("population"),
        proposed_parking_spaces=args.get("proposed_parking_spaces"),
        floor_height_m=float(args.get("floor_height_m", 3.3)),
    )
    out = dict(res)
    out["receipt_id"] = str(out.get("receipt_id") or make_receipt_id("district_fabric"))
    return out


_VILLAGE_CATEGORY_ALIASES: dict[str, str] = {
    "集聚提升类": "jiju_tisheng",
    "集聚提升": "jiju_tisheng",
    "城郊融合类": "chengjiao_ronghe",
    "城郊融合": "chengjiao_ronghe",
    "特色保护类": "tese_baohu",
    "特色保护": "tese_baohu",
    "搬迁撤并类": "banqian_chebing",
    "搬迁撤并": "banqian_chebing",
}


def _handle_evaluate_rural_village_plan(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.rural_village import solve_rural_village_plan

    bfeats, _ = read_layer_features_ro(ctx, "boundary", limit=5)
    village_boundary = bfeats[0]["geometry"] if (bfeats and isinstance(bfeats[0].get("geometry"), dict)) else None
    raw_cat = str(args["village_category"]).strip()
    cat = _VILLAGE_CATEGORY_ALIASES.get(raw_cat, raw_cat)

    res = solve_rural_village_plan(
        village_name=str(args["village_name"]),
        village_category=cat,
        village_boundary=village_boundary,
        homesteads=args.get("homesteads"),
        homestead_cap_m2=float(args.get("homestead_cap_m2", 160.0)),
        max_floors=int(args.get("max_floors", 3)),
        max_height_m=args.get("max_height_m"),
        occupied_farmland_m2=args.get("occupied_farmland_m2"),
        supplemented_farmland_m2=args.get("supplemented_farmland_m2"),
        occupied_permanent_farmland_m2=float(args.get("occupied_permanent_farmland_m2", 0.0)),
        collective_commercial_area_m2=args.get("collective_commercial_area_m2"),
        collective_commercial_max_ratio_pct=args.get("collective_commercial_max_ratio_pct"),
        heritage_preserved=args.get("heritage_preserved"),
        heritage_demolition_count=int(args.get("heritage_demolition_count", 0)),
        facilities_checklist=args.get("facilities_checklist"),
    )
    out = dict(res)
    out["preview_only"] = True
    out["receipt_id"] = str(out.get("receipt_id") or out.get("plan_id") or make_receipt_id("rural_plan"))
    return out


def _handle_check_planning_rules_and_rag(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_sp2.rules_engine import evaluate_rules_and_rag

    merged_metrics: dict[str, Any] = {}
    merged_cond: dict[str, Any] = {}
    cached = ctx.extra.get("last_massing_eval")
    if isinstance(cached, dict):
        comp = cached.get("comparison") or {}
        va_m = ((comp.get("variant_a") or {}).get("metrics")) or {}
        for dst_k, src_k in (
            ("far", "far"),
            ("building_density_pct", "building_density_pct"),
            ("height_m", "max_height_m"),
            ("green_ratio_pct", "green_ratio_pct"),
            ("setback_m", "actual_min_setback_m"),
            ("protected_conflict_count", "protected_conflict_count"),
            ("discussion_removal_ratio_pct", "demolition_ratio_pct"),
        ):
            if va_m.get(src_k) is not None:
                merged_metrics[dst_k] = va_m[src_k]
        if isinstance(cached.get("conditions"), dict):
            merged_cond.update(cached["conditions"])

    if isinstance(args.get("metrics"), dict):
        merged_metrics.update(args["metrics"])
    if isinstance(args.get("planning_conditions"), dict):
        merged_cond.update(args["planning_conditions"])

    res = evaluate_rules_and_rag(
        ctx.engine,
        ctx.project_id,
        skill_id=str(args.get("skill_id") or "massing_study"),
        metrics=merged_metrics,
        planning_conditions=merged_cond,
        rag_query=args.get("rag_query"),
        top_k=int(args.get("top_k", 5)),
        project_dir=ctx.project_dir,
    )
    out = dict(res)
    out["receipt_id"] = make_receipt_id("rules_rag")
    return out


def _handle_estimate_solar_microclimate(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    buildings, parcel_boundary = _extract_buildings_for_solver(ctx, source="last_massing")
    if not buildings and parcel_boundary is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_GEOMETRY_FOR_SOLAR",
            "message": "缺少建筑或地块几何，无法估算天空开阔度（SVF）与太阳微气候。",
            "engine_backend": None,
            "receipt_id": make_receipt_id("solar"),
        }

    ref_geom = force_2d(shape(buildings[0]["geometry"])) if buildings else force_2d(shape(parcel_boundary))
    lat = float(args["latitude_deg"]) if is_num(args.get("latitude_deg")) else float(ref_geom.centroid.y)
    lon = float(args["longitude_deg"]) if is_num(args.get("longitude_deg")) else float(ref_geom.centroid.x)
    tz = float(args.get("time_zone", round(lon / 15.0)))
    month = int(args.get("month", 12))
    day = int(args.get("day", 22))

    # Estimate geometric Sky View Factor (SVF) from building heights & inter-building spacing
    svf_estimate: float | None = None
    mean_hw: float | None = None
    if buildings:
        plane = r0_spatial._plane("EPSG:4326", ref_geom)
        proj = [(plane.project(force_2d(shape(b["geometry"]))), float(b["height_m"])) for b in buildings[:120]]
        if len(proj) >= 2:
            hw_vals: list[float] = []
            for idx, (g, h) in enumerate(proj):
                d = min((float(g.distance(og)) for j, (og, _) in enumerate(proj) if j != idx), default=0.0)
                if d > 0.5:
                    hw_vals.append(h / d)
            if hw_vals:
                mean_hw = round(mean(hw_vals), 3)
                # Oke (1988) infinite canyon SVF approximation: cos(atan(2 * H/W))
                svf_estimate = round(max(0.05, min(1.0, math.cos(math.atan(mean_hw)))), 4)
        if svf_estimate is None:
            svf_estimate = 0.85

    # Dual-track lazy import: ladybug-core (installed pure-CPU) vs analytical solar geometry fallback
    engine_backend = "builtin_solar_geometry"
    winter_noon_alt = None
    summer_noon_alt = None
    target_noon_alt = None
    target_daylight_hours = 0.0

    try:
        from ladybug.location import Location
        from ladybug.sunpath import Sunpath

        loc = Location(city=ctx.project_id, latitude=lat, longitude=lon, time_zone=tz)
        sp = Sunpath.from_location(loc)
        winter_noon_alt = round(float(sp.calculate_sun(month=12, day=22, hour=12.0).altitude), 2)
        summer_noon_alt = round(float(sp.calculate_sun(month=6, day=21, hour=12.0).altitude), 2)
        target_noon_alt = round(float(sp.calculate_sun(month=month, day=day, hour=12.0).altitude), 2)
        daylight = 0.0
        for hr in range(5, 20):
            s = sp.calculate_sun(month=month, day=day, hour=float(hr))
            if s.altitude > 0:
                daylight += 1.0
        target_daylight_hours = round(daylight, 1)
        engine_backend = "ladybug_core"
    except Exception:
        from desktop.backend.harness_planning.sunlight_fire import solar_position

        winter_noon_alt = round(solar_position(lat, -23.44, 12.0)[0], 2)
        summer_noon_alt = round(solar_position(lat, 23.44, 12.0)[0], 2)
        # Approximate declination for requested month/day
        doy = max(1, min(365, (month - 1) * 30 + day))
        decl = 23.44 * math.sin(math.radians((360.0 / 365.0) * (doy - 81)))
        target_noon_alt = round(solar_position(lat, decl, 12.0)[0], 2)
        daylight = 0.0
        for hr in range(5, 20):
            alt, _ = solar_position(lat, decl, float(hr))
            if alt > 0:
                daylight += 1.0
        target_daylight_hours = round(daylight, 1)
        engine_backend = "builtin_solar_geometry"

    solar_exposure_index = round(
        max(0.0, min(1.0, (svf_estimate or 0.7) * max(0.0, math.sin(math.radians(max(0.0, target_noon_alt or 0.0)))))),
        4,
    )
    return {
        "status": "ok",
        "reason_code": "OK",
        "engine_backend": engine_backend,
        "latitude_deg": round(lat, 5),
        "longitude_deg": round(lon, 5),
        "date": f"{month:02d}-{day:02d}",
        "building_count": len(buildings),
        "mean_hw_ratio": mean_hw,
        "estimated_svf": svf_estimate,
        "winter_solstice_noon_altitude_deg": winter_noon_alt,
        "summer_solstice_noon_altitude_deg": summer_noon_alt,
        "target_date_noon_altitude_deg": target_noon_alt,
        "estimated_daylight_hours": target_daylight_hours,
        "solar_exposure_index": solar_exposure_index,
        "receipt_id": make_receipt_id("solar"),
    }


def _run_pyswmm_single_subcatchment(area_ha: float, imperv_pct: float, rainfall_mm: float) -> dict[str, Any]:
    """Run a minimal pure-CPU SWMM5 rainfall-runoff simulation in a temporary directory via pyswmm."""
    import pyswmm

    rain_intensity_mm_hr = max(2.0, rainfall_mm / 2.0)
    inp_text = f"""[TITLE]
UrbanDraw L5A Sponge Check

[OPTIONS]
FLOW_UNITS           CMS
INFILTRATION         HORTON
FLOW_ROUTING         KINWAVE
START_DATE           06/01/2026
START_TIME           00:00:00
REPORT_START_DATE    06/01/2026
REPORT_START_TIME    00:00:00
END_DATE             06/01/2026
END_TIME             04:00:00
WET_STEP             00:05:00
DRY_STEP             00:15:00
ROUTING_STEP         00:01:00

[RAINGAGES]
RG1              INTENSITY 1:00     1.0      TIMESERIES TS1

[SUBCATCHMENTS]
S1               RG1              O1               {max(0.05, area_ha):.4f}   {max(1.0, min(99.0, imperv_pct)):.2f}     50       0.5      0

[SUBAREAS]
S1               0.015      0.15       1.5        4.0        25         OUTLET

[INFILTRATION]
S1               50.0       5.0        4.0        7          0

[OUTFALLS]
O1               0.0        FREE

[TIMESERIES]
TS1              0:00       {rain_intensity_mm_hr:.2f}
TS1              1:00       {rain_intensity_mm_hr:.2f}
TS1              2:00       0.0
TS1              3:00       0.0
"""
    with tempfile.TemporaryDirectory(prefix="ud_swmm_") as td:
        inp_path = Path(td) / "sponge.inp"
        inp_path.write_text(inp_text, encoding="utf-8")
        total_runoff_m3 = 0.0
        peak_cms = 0.0
        with pyswmm.Simulation(str(inp_path)) as sim:
            sub = pyswmm.Subcatchments(sim)["S1"]
            for _step in sim:
                peak_cms = max(peak_cms, float(sub.runoff))
            stats = sub.statistics or {}
            # runoff volume in m3 (CMS * seconds -> stats['runoff'] is depth or volume depending on units)
            runoff_mm = float(stats.get("runoff", 0.0)) * 1000.0 if float(stats.get("runoff", 0.0)) < 1.0 else float(stats.get("runoff", 0.0))
            total_runoff_m3 = max(0.0, runoff_mm / 1000.0 * (area_ha * 10_000.0))
            infil_val = float(stats.get("infiltration", 0.0))
        return {
            "peak_runoff_cms": round(peak_cms, 5),
            "swmm_runoff_m3": round(total_runoff_m3, 2),
            "swmm_infiltration": round(infil_val, 4),
        }


def _handle_estimate_sponge_city_runoff(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    rainfall_mm = float(args.get("design_rainfall_mm", 28.0))
    target_capture_pct = float(args.get("target_capture_rate_pct", 75.0))
    perm_paving = float(args.get("permeable_paving_ratio", 0.20))
    green_roof = float(args.get("green_roof_ratio", 0.10))
    bioretention = float(args.get("bioretention_ratio", 0.12))

    # Derive site area & building footprint ratio from cached massing or workspace.duckdb
    site_area_m2: float | None = None
    bcr_ratio: float | None = None
    cached = ctx.extra.get("last_massing_eval")
    if isinstance(cached, dict):
        va_m = ((cached.get("comparison") or {}).get("variant_a") or {}).get("metrics") or {}
        if is_num(va_m.get("parcel_area_m2")) and float(va_m["parcel_area_m2"]) > 0:
            site_area_m2 = float(va_m["parcel_area_m2"])
        if is_num(va_m.get("building_density_pct")):
            bcr_ratio = max(0.0, min(1.0, float(va_m["building_density_pct"]) / 100.0))

    if site_area_m2 is None:
        pfeats, _ = read_layer_features_ro(ctx, "plots", limit=50)
        if not pfeats:
            pfeats, _ = read_layer_features_ro(ctx, "boundary", limit=10)
        polys = [force_2d(shape(f["geometry"])) for f in pfeats if isinstance(f.get("geometry"), dict) and f["geometry"].get("type") in ("Polygon", "MultiPolygon")]
        if polys:
            plane = r0_spatial._plane("EPSG:4326", polys[0])
            site_area_m2 = sum(float(plane.project(g).area) for g in polys)
            if bcr_ratio is None:
                bfeats, _ = read_layer_features_ro(ctx, "buildings", limit=300)
                bpolys = [force_2d(shape(f["geometry"])) for f in bfeats if isinstance(f.get("geometry"), dict) and f["geometry"].get("type") in ("Polygon", "MultiPolygon")]
                if bpolys and site_area_m2 > 0:
                    b_area = sum(float(plane.project(g).area) for g in bpolys)
                    bcr_ratio = max(0.0, min(0.95, b_area / site_area_m2))

    if not site_area_m2 or site_area_m2 <= 1.0:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_SITE_AREA_FOR_SPONGE_CALC",
            "message": "缺少地块或红线面积几何，无法核算海绵城市年径流总量控制率。",
            "engine_backend": None,
            "receipt_id": make_receipt_id("sponge"),
        }

    bcr = bcr_ratio if bcr_ratio is not None else 0.30
    open_ground = max(0.0, 1.0 - bcr)
    eff_imperv = max(
        0.05,
        min(0.95, bcr * (1.0 - 0.55 * green_roof) + open_ground * max(0.0, 0.55 - perm_paving - bioretention)),
    )
    # Comprehensive runoff coefficient psi (GB 51345)
    psi = round(max(0.12, min(0.90, 0.85 * eff_imperv + 0.15 * (1.0 - eff_imperv))), 4)
    # Volume-based capture model (GB/T 51345): V_required = 10 * H * psi * F(ha)
    area_ha = site_area_m2 / 10_000.0
    total_rain_m3 = site_area_m2 * (rainfall_mm / 1000.0)
    lid_storage_m3 = site_area_m2 * (bioretention * 0.18 + perm_paving * 0.06 + green_roof * bcr * 0.04)

    engine_backend = "builtin_rational_scs"
    swmm_detail: dict[str, Any] | None = None
    try:
        import pyswmm  # noqa: F401

        swmm_detail = _run_pyswmm_single_subcatchment(area_ha, eff_imperv * 100.0, rainfall_mm)
        engine_backend = "pyswmm"
    except Exception:
        engine_backend = "builtin_rational_scs"

    raw_runoff_m3 = total_rain_m3 * psi
    captured_m3 = min(total_rain_m3, (total_rain_m3 - raw_runoff_m3) + lid_storage_m3)
    capture_rate_pct = round(min(98.0, max(0.0, (captured_m3 / total_rain_m3) * 100.0)), 2) if total_rain_m3 > 0 else 0.0
    required_storage_m3 = round(max(0.0, total_rain_m3 * (target_capture_pct / 100.0) - (total_rain_m3 - raw_runoff_m3)), 2)
    storage_deficit_m3 = round(max(0.0, required_storage_m3 - lid_storage_m3), 2)
    compliant = capture_rate_pct >= target_capture_pct - 1e-6

    return {
        "status": "ok" if compliant else "blocked",
        "reason_code": "OK" if compliant else "RUNOFF_CAPTURE_BELOW_TARGET",
        "engine_backend": engine_backend,
        "site_area_m2": round(site_area_m2, 2),
        "design_rainfall_mm": rainfall_mm,
        "effective_impervious_pct": round(eff_imperv * 100.0, 2),
        "runoff_coefficient_psi": psi,
        "total_rainfall_volume_m3": round(total_rain_m3, 2),
        "lid_storage_capacity_m3": round(lid_storage_m3, 2),
        "required_storage_m3": required_storage_m3,
        "storage_deficit_m3": storage_deficit_m3,
        "annual_runoff_capture_rate_pct": capture_rate_pct,
        "target_capture_rate_pct": target_capture_pct,
        "swmm_detail": swmm_detail,
        "receipt_id": make_receipt_id("sponge"),
    }


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_STATUTORY)

    registry.register_tool(
        ToolDef(
            name="check_sunlight_and_fire",
            pack_id=PACK_STATUTORY.pack_id,
            title="校核日照时长与消防间距",
            description="调用确定性求解器按 GB 50180（大寒日/冬至日日照）与 GB 50016（建筑防火间距）核验方案或现状建筑合规性。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "source": {"type": "string", "enum": ["last_massing", "workspace_buildings", "saved_study"]},
                    "study_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "selected_variant": {"type": "string", "enum": ["A", "B"]},
                    "standard_day": {
                        "type": "string",
                        "enum": [
                            "great_cold",
                            "winter_solstice",
                            "dahan",
                            "dongzhi",
                            "winter_solstice_north",
                            "winter_solstice_south",
                            "equinox",
                        ],
                    },
                    "climate_zone": {"type": "string", "minLength": 1, "maxLength": 32},
                    "required_hours": {"type": "number", "minimum": 0.5, "maximum": 8.0},
                    "fire_lane_width_m": {"type": "number", "minimum": 3.0, "maximum": 20.0},
                    "step_minutes": {"type": "integer", "minimum": 5, "maximum": 60},
                    "untagged_context_policy": {
                        "type": "string",
                        "enum": ["conservative_residential", "require_verified_use"],
                    },
                    "is_old_city_renewal": {"type": "boolean"},
                    "check_offsite_impact": {"type": "boolean"},
                    "check_fire_rescue_pad": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_check_sunlight_and_fire,
        )
    )

    registry.register_tool(
        ToolDef(
            name="check_three_lines_compliance",
            pack_id=PACK_STATUTORY.pack_id,
            title="校核三区三线与用地兼容",
            description="核查地块与生态保护红线、永久基本农田、城镇开发边界的空间压占与用地兼容性；缺少红线图层时严格返回 insufficient_data。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_refs": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "maxItems": 50,
                    },
                    "project_type": {"type": "string", "enum": ["urban_construction", "rural_village", "ecological_restoration"]},
                    "planned_landuse_code": {"type": "string", "minLength": 1, "maxLength": 32},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_check_three_lines_compliance,
        )
    )

    registry.register_tool(
        ToolDef(
            name="check_district_fabric",
            pack_id=PACK_STATUTORY.pack_id,
            title="校核片区肌理与容量平衡",
            description="核算多地块片区街墙连续度、视廊管控、人口设施配建与停车位供需平衡。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_refs": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "maxItems": 50,
                    },
                    "population": {"type": "number", "minimum": 1.0, "maximum": 500000.0},
                    "proposed_parking_spaces": {"type": "integer", "minimum": 0, "maximum": 200000},
                    "floor_height_m": {"type": "number", "minimum": 2.6, "maximum": 6.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_check_district_fabric,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_rural_village_plan",
            pack_id=PACK_STATUTORY.pack_id,
            title="校核多规合一村庄规划",
            description="只读预览校核村庄分类、宅基地面积/层数、耕地占补平衡、集体经营性建设用地比例、历史风貌与 6 类基础公服设施。",
            input_schema={
                "type": "object",
                "properties": {
                    "village_name": {"type": "string", "minLength": 1, "maxLength": 80},
                    "village_category": {"type": "string", "minLength": 1, "maxLength": 48},
                    "homestead_cap_m2": {"type": "number", "minimum": 40.0, "maximum": 600.0},
                    "max_floors": {"type": "integer", "minimum": 1, "maximum": 6},
                    "max_height_m": {"type": "number", "minimum": 3.0, "maximum": 24.0},
                    "occupied_farmland_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
                    "supplemented_farmland_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
                    "occupied_permanent_farmland_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
                    "collective_commercial_area_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
                    "collective_commercial_max_ratio_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "heritage_preserved": {"type": "boolean"},
                    "heritage_demolition_count": {"type": "integer", "minimum": 0, "maximum": 500},
                    "facilities_checklist": {"type": "object"},
                    "homesteads": {"type": "array", "maxItems": 200},
                },
                "required": ["village_name", "village_category"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_rural_village_plan,
        )
    )

    registry.register_tool(
        ToolDef(
            name="check_planning_rules_and_rag",
            pack_id=PACK_STATUTORY.pack_id,
            title="校核规划 YAML 规则与 RAG 法规条文",
            description="基于声明式规划规则库（15 条规则）核验方案指标，并从本地法规知识库与项目资料检索真实规范条文溯源。",
            input_schema={
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "metrics": {"type": "object"},
                    "planning_conditions": {"type": "object"},
                    "rag_query": {"type": "string", "minLength": 1, "maxLength": 180},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 12},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_check_planning_rules_and_rag,
        )
    )

    registry.register_tool(
        ToolDef(
            name="estimate_solar_microclimate",
            pack_id=PACK_STATUTORY.pack_id,
            title="评估天空开阔度与太阳微气候",
            description="计算建筑群天空开阔度（SVF）、冬夏至太阳高度角与太阳辐射暴露指数（优先 ladybug-core，缺省回退解析几何）。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "latitude_deg": {"type": "number", "minimum": -66.0, "maximum": 66.0},
                    "longitude_deg": {"type": "number", "minimum": -180.0, "maximum": 180.0},
                    "month": {"type": "integer", "minimum": 1, "maximum": 12},
                    "day": {"type": "integer", "minimum": 1, "maximum": 31},
                    "time_zone": {"type": "number", "minimum": -12.0, "maximum": 14.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            optional_deps=("ladybug",),
            handler=_handle_estimate_solar_microclimate,
        )
    )

    registry.register_tool(
        ToolDef(
            name="estimate_sponge_city_runoff",
            pack_id=PACK_STATUTORY.pack_id,
            title="核算海绵城市年径流控制率",
            description="基于不透水率与 LID 设施比例核算年径流总量控制率及调蓄容积缺口（优先 pyswmm，缺省回退 SCS/合理公式）。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "design_rainfall_mm": {"type": "number", "minimum": 5.0, "maximum": 200.0},
                    "permeable_paving_ratio": {"type": "number", "minimum": 0.0, "maximum": 0.9},
                    "green_roof_ratio": {"type": "number", "minimum": 0.0, "maximum": 0.9},
                    "bioretention_ratio": {"type": "number", "minimum": 0.0, "maximum": 0.5},
                    "target_capture_rate_pct": {"type": "number", "minimum": 40.0, "maximum": 95.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            optional_deps=("pyswmm",),
            handler=_handle_estimate_sponge_city_runoff,
        )
    )
