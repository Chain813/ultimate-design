"""Pack 4 (`pack_editing_massing`, 6 tools): spatial ops preview, S4 massing eval/optimize/save, proposal tree."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from shapely import force_2d
from shapely.geometry import LineString, mapping, shape

from desktop.backend.harness_core.tool_execution import begin_tool_commit
from desktop.backend.harness_core.tool_packs import (
    get_mcp_server,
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
from desktop.backend.harness_r0 import spatial as r0_spatial
from desktop.backend.harness_sp1.store import ProposalTreeStore, StoreError, WorkingAnchorStore

PACK_EDITING_MASSING = ToolPack(
    pack_id="pack_editing_massing",
    title="空间编辑与参数化体块推敲",
    description="无坐标手写的空间预览运算、S4 参数化 3D 体块评估与确定性多目标自优化、方案入库及版本树分支/回滚。",
    default_loaded_for_modes=("parcel_massing",),
)


def _resolve_parcel(ctx: ToolContext, parcel_ref: str | None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Resolve a selectable parcel & protected locks strictly from workspace.duckdb / anchors (zero model coords)."""
    protected: list[dict[str, Any]] = []
    if ctx.engine is not None:
        try:
            from desktop.backend.harness_s4.engine import list_massing_parcels

            catalog = list_massing_parcels(ctx.engine, ctx.project_id, Path(ctx.project_dir))
            parcels = catalog.get("parcels") or []
            protected = list(catalog.get("protected_locks") or [])
            if parcel_ref:
                for p in parcels:
                    if p.get("parcel_ref") == parcel_ref or str(p.get("parcel_ref", "")).endswith(f"_{parcel_ref}") or p.get("name") == parcel_ref:
                        return p, protected
            if parcels:
                return parcels[0], protected
        except Exception:
            pass

    # Read-only fallback directly from workspace.duckdb `plots` / `fused_plots` / `boundary`
    for tbl in ("plots", "fused_plots", "boundary"):
        feats, _ = read_layer_features_ro(ctx, tbl, limit=100)
        poly_feats = [
            f for f in feats
            if isinstance(f.get("geometry"), dict) and f["geometry"].get("type") in ("Polygon", "MultiPolygon")
        ]
        if not poly_feats:
            continue
        chosen = None
        if parcel_ref:
            for f in poly_feats:
                fid = str(f["id"])
                if parcel_ref in (fid, f"plot_{fid}", f["properties"].get("name"), f["properties"].get("feature_ref")):
                    chosen = f
                    break
        if chosen is None:
            chosen = poly_feats[0]
        props = chosen.get("properties") or {}
        defaults: dict[str, Any] = {}
        for dst_k, src_k in (
            ("max_far", "target_far"),
            ("max_density_pct", "target_bcr"),
            ("max_height_m", "height_limit_m"),
            ("min_setback_m", "setback_m"),
            ("min_green_ratio_pct", "target_green_ratio"),
        ):
            v = props.get(src_k)
            if is_num(v):
                fv = float(v)
                if dst_k in ("max_density_pct", "min_green_ratio_pct") and 0.0 < fv <= 1.0:
                    fv *= 100.0
                defaults[dst_k] = fv
        pref = f"plot_{chosen['id']}" if tbl in ("plots", "fused_plots") else str(chosen["id"])
        return {
            "parcel_ref": pref,
            "name": str(props.get("name") or pref),
            "geometry": chosen["geometry"],
            "defaults": defaults,
        }, protected

    # WorkingAnchorStore polygon anchor fallback
    try:
        anchors = WorkingAnchorStore(ctx.project_dir, ctx.project_id).list().get("items") or []
        for anc in anchors:
            g = anc.get("geometry")
            if isinstance(g, dict) and g.get("type") in ("Polygon", "MultiPolygon"):
                if not parcel_ref or anc.get("anchor_id") == parcel_ref:
                    return {
                        "parcel_ref": str(anc["anchor_id"]),
                        "name": str(anc.get("label") or anc["anchor_id"]),
                        "geometry": g,
                        "defaults": {},
                    }, protected
    except Exception:
        pass
    return None, protected


def _extract_massing_buildings(fc: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(fc, dict):
        return []
    out: list[dict[str, Any]] = []
    for feat in fc.get("features") or []:
        props = feat.get("properties") or {}
        if props.get("op") != "massing":
            continue
        geom = feat.get("geometry")
        if not isinstance(geom, dict):
            continue
        out.append({
            "building_id": str(props.get("feature_ref") or feat.get("id") or f"bldg_{len(out) + 1}"),
            "height_m": float(props.get("height_m") or 12.0),
            "floors": int(props.get("top_floors") or props.get("floors") or 3),
            "is_residential": True,
            "geometry": geom,
        })
    return out


def _resolve_features_by_refs(ctx: ToolContext, layer: str, target_refs: list[str] | None) -> list[dict[str, Any]]:
    feats, _ = read_layer_features_ro(ctx, layer, limit=200)
    valid = [f for f in feats if isinstance(f.get("geometry"), dict)]
    if target_refs:
        wanted = set(str(r) for r in target_refs)
        matched = [
            f for f in valid
            if str(f["id"]) in wanted
            or f"plot_{f['id']}" in wanted
            or str(f["properties"].get("feature_ref")) in wanted
            or str(f["properties"].get("name")) in wanted
        ]
        if matched:
            return matched
    # Also check working anchors when target_refs match anchor IDs
    if target_refs:
        try:
            anchors = WorkingAnchorStore(ctx.project_dir, ctx.project_id).list().get("items") or []
            wanted = set(str(r) for r in target_refs)
            anc_feats = [
                {
                    "type": "Feature",
                    "id": a["anchor_id"],
                    "geometry": a["geometry"],
                    "properties": {"feature_ref": a["anchor_id"], "label": a["label"], **(a.get("properties") or {})},
                }
                for a in anchors
                if a.get("anchor_id") in wanted
            ]
            if anc_feats:
                return anc_feats
        except Exception:
            pass
    return valid[:10]


def _handle_run_spatial_op_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_sp1 import spatial_ops

    op = str(args["op"])
    layer = str(args.get("layer") or "plots")
    target_refs = args.get("target_refs")
    feats = _resolve_features_by_refs(ctx, layer, target_refs)
    if not feats:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_TARGET_FEATURES",
            "op": op,
            "layer": layer,
            "receipt_id": make_receipt_id("spatial_op"),
        }

    if op == "measure":
        res = spatial_ops.op_measure(feats)
        return {
            **res,
            "receipt_id": make_receipt_id("op_measure"),
        }

    if op == "buffer":
        dist_m = float(args.get("distance_m", 10.0))
        res = spatial_ops.op_buffer(
            feats,
            dist_m,
            cap_style=str(args.get("cap_style", "round")),
            dissolve=bool(args.get("dissolve", False)),
        )
        out = {**res, "receipt_id": make_receipt_id("op_buffer")}
        if isinstance(res.get("features"), dict):
            out["overlay_geojson"] = res["features"]
        return out

    if op == "merge_polygons":
        polys = [f for f in feats if f["geometry"].get("type") in ("Polygon", "MultiPolygon")]
        if len(polys) < 2:
            return {
                "status": "insufficient_data",
                "reason_code": "NEED_AT_LEAST_TWO_POLYGONS",
                "op": op,
                "receipt_id": make_receipt_id("op_merge"),
            }
        res = spatial_ops.op_merge_polygons(polys)
        out = {**res, "receipt_id": make_receipt_id("op_merge")}
        if isinstance(res.get("geometry"), dict):
            out["overlay_geojson"] = {
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "geometry": res["geometry"], "properties": {"layer": "op_merge_preview", "op": "merge_polygons"}}],
            }
        return out

    if op == "split_polygon":
        polys = [f for f in feats if f["geometry"].get("type") in ("Polygon", "MultiPolygon")]
        if not polys:
            return {
                "status": "insufficient_data",
                "reason_code": "NO_POLYGON_TO_SPLIT",
                "op": op,
                "receipt_id": make_receipt_id("op_split"),
            }
        poly_g = force_2d(shape(polys[0]["geometry"]))
        minx, miny, maxx, maxy = poly_g.bounds
        cx, cy = poly_g.centroid.x, poly_g.centroid.y
        pad_x = max(1e-4, (maxx - minx) * 0.25)
        pad_y = max(1e-4, (maxy - miny) * 0.25)
        axis = str(args.get("split_axis") or "vertical")
        if axis == "horizontal":
            cut = LineString([(minx - pad_x, cy), (maxx + pad_x, cy)])
        else:
            cut = LineString([(cx, miny - pad_y), (cx, maxy + pad_y)])
        res = spatial_ops.op_split_polygon(polys[0], mapping(cut))
        out = {**res, "split_axis": axis, "receipt_id": make_receipt_id("op_split")}
        if isinstance(res.get("features"), dict):
            out["overlay_geojson"] = res["features"]
        return out

    if op == "reclassify":
        target_lu = str(args.get("target_landuse") or "R2").strip()[:32]
        reclassified_feats = []
        for f in feats:
            reclassified_feats.append({
                "type": "Feature",
                "id": f["id"],
                "geometry": f["geometry"],
                "properties": {
                    **(f.get("properties") or {}),
                    "layer": "reclassify_preview",
                    "op": "reclassify",
                    "proposed_landuse": target_lu,
                },
            })
        return {
            "status": "ok",
            "reason_code": "OK",
            "op": "reclassify",
            "preview_only": True,
            "target_landuse": target_lu,
            "affected_count": len(reclassified_feats),
            "affected_refs": [str(f["id"]) for f in reclassified_feats],
            "overlay_geojson": {"type": "FeatureCollection", "features": reclassified_feats},
            "receipt_id": make_receipt_id("op_reclass"),
        }

    return {
        "status": "blocked",
        "reason_code": "UNSUPPORTED_SPATIAL_OP",
        "op": op,
        "receipt_id": make_receipt_id("spatial_op"),
    }


_STANDARD_DAY_ALIASES: dict[str, str] = {
    "great_cold": "dahan",
    "winter_solstice": "dongzhi",
}


def _load_offparcel_context_buildings(
    ctx: ToolContext,
    parcel_geom: dict[str, Any] | None,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Read off-parcel surrounding existing buildings strictly read-only from `workspace.duckdb`."""
    parcel_poly = None
    if isinstance(parcel_geom, dict):
        try:
            pg = force_2d(shape(parcel_geom))
            if not pg.is_empty:
                parcel_poly = pg if pg.is_valid else pg.buffer(0)
        except Exception:
            parcel_poly = None

    bldg_feats, _ = read_layer_features_ro(ctx, "buildings", limit=limit)
    out: list[dict[str, Any]] = []
    for f in bldg_feats:
        g = f.get("geometry")
        if not isinstance(g, dict) or g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        raw_id = str(f.get("id") or "").strip()
        if not raw_id:
            continue
        try:
            bg = force_2d(shape(g))
            if bg.is_empty:
                continue
            if parcel_poly is not None and parcel_poly.covers(bg.centroid):
                continue
        except Exception:
            continue
        bid = raw_id if raw_id.startswith("ws_bldg_") else f"ws_bldg_{raw_id}"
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
            "floors": int(round(float(fl))) if (is_num(fl) and float(fl) > 0) else max(1, int(round(height_m / 3.0))),
            "role": "context",
            "use_verified": False,
            "geometry": g,
        })
    return out


def _handle_evaluate_s4_massing(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.conditions_ledger import resolve_effective_planning_conditions
    from desktop.backend.harness_s4.engine import (
        build_default_massing_variants,
        evaluate_massing_comparison,
    )

    parcel, protected = _resolve_parcel(ctx, args.get("parcel_ref"))
    if parcel is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_PARCEL_AVAILABLE",
            "message": "当前工程缺少可推敲地块几何（plots/boundary/anchors）。",
            "receipt_id": make_receipt_id("s4_eval"),
        }

    raw_conditions = {**(parcel.get("defaults") or {}), **(args.get("conditions") or {})}
    eff_conditions, locked_meta = resolve_effective_planning_conditions(
        ctx.project_dir,
        ctx.project_id,
        raw_conditions,
    )
    defaults = build_default_massing_variants(eff_conditions)
    va = args.get("variant_a") or defaults["variant_a"]
    vb = args.get("variant_b") or defaults["variant_b"]

    comp = evaluate_massing_comparison(
        ctx.engine,
        ctx.project_id,
        parcel["geometry"],
        parcel["parcel_ref"],
        parcel["name"],
        raw_conditions,
        va,
        vb,
        origin="ai",
        protected_geoms=protected,
        auto_repair=bool(args.get("auto_repair", False)),
        include_rag=bool(args.get("include_rag", False)),
        project_dir=ctx.project_dir,
    )
    final_locked_meta = comp.get("locked_conditions_meta") or locked_meta

    var_a = comp.get("variant_a") or {}
    var_b = comp.get("variant_b") or {}
    receipt_id = make_receipt_id("s4_eval")
    ctx.extra["last_massing_eval"] = {
        "receipt_id": receipt_id,
        "parcel_ref": parcel["parcel_ref"],
        "parcel_name": parcel["name"],
        "parcel_geometry": parcel["geometry"],
        "conditions": comp.get("conditions") or eff_conditions,
        "locked_conditions_meta": final_locked_meta,
        "comparison": comp,
        "selected_variant": "A",
    }

    return {
        "status": var_a.get("status", comp.get("status", "ok")),
        "reason_code": var_a.get("reason_code", "OK"),
        "receipt_id": receipt_id,
        "parcel_ref": parcel["parcel_ref"],
        "parcel_name": parcel["name"],
        "conditions": comp.get("conditions") or eff_conditions,
        "locked_conditions_meta": final_locked_meta,
        "variant_a": {
            "status": var_a.get("status"),
            "reason_code": var_a.get("reason_code"),
            "params": var_a.get("params"),
            "metrics": var_a.get("metrics"),
            "violations": var_a.get("violations") or [],
            "repair_rounds_used": var_a.get("repair_rounds_used", 0),
        },
        "variant_b": {
            "status": var_b.get("status"),
            "reason_code": var_b.get("reason_code"),
            "params": var_b.get("params"),
            "metrics": var_b.get("metrics"),
            "violations": var_b.get("violations") or [],
            "repair_rounds_used": var_b.get("repair_rounds_used", 0),
        },
        "overlay_geojson": var_a.get("features"),
    }


def _handle_optimize_s4_massing_params(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.conditions_ledger import (
        ContextBuildingOverrideStore,
        expand_context_overrides_map,
        resolve_effective_planning_conditions,
    )
    from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
    from desktop.backend.harness_s4.engine import (
        build_default_massing_variants,
        evaluate_massing_comparison,
        evaluate_massing_variant,
        sanitize_planning_conditions,
    )

    parcel, protected = _resolve_parcel(ctx, args.get("parcel_ref"))
    if parcel is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_PARCEL_AVAILABLE",
            "receipt_id": make_receipt_id("s4_opt"),
        }

    cached = ctx.extra.get("last_massing_eval") if isinstance(ctx.extra.get("last_massing_eval"), dict) else {}
    raw_conditions = {
        **(parcel.get("defaults") or {}),
        **(cached.get("conditions") or {}),
        **(args.get("conditions") or {}),
    }
    eff_cond_raw, locked_meta = resolve_effective_planning_conditions(
        ctx.project_dir,
        ctx.project_id,
        raw_conditions,
    )
    conditions = sanitize_planning_conditions(eff_cond_raw)
    defaults = build_default_massing_variants(conditions)
    base_params = dict(
        args.get("initial_params")
        or ((cached.get("comparison") or {}).get("variant_a") or {}).get("params")
        or defaults["variant_a"]
    )
    check_sf = bool(args.get("check_sunlight_fire", True))
    max_candidates = int(args.get("max_candidates", 24))
    target_far = float(args["target_far"]) if is_num(args.get("target_far")) else (conditions.get("max_far") or 2.0) * 0.85
    if is_num(conditions.get("max_far")):
        target_far = min(target_far, float(conditions["max_far"]))
    climate_zone = args.get("climate_zone")
    raw_day = args.get("standard_day")
    standard_day = _STANDARD_DAY_ALIASES.get(str(raw_day).strip().lower(), raw_day) if raw_day else None

    raw_overrides: dict[str, dict[str, Any]] = {}
    if ctx.project_dir and Path(ctx.project_dir).exists():
        try:
            raw_overrides = ContextBuildingOverrideStore(ctx.project_dir, ctx.project_id).get_overrides_map()
        except Exception:
            raw_overrides = {}
    overrides_map = expand_context_overrides_map(raw_overrides)
    eff_old_city = bool(eff_cond_raw.get("is_old_city_renewal"))
    ctx_bldgs = _load_offparcel_context_buildings(ctx, parcel.get("geometry"), limit=200) if check_sf else []

    def _eval_candidate(params: dict[str, Any]) -> dict[str, Any]:
        ev = evaluate_massing_variant(
            parcel["geometry"],
            params,
            conditions,
            parcel_ref=parcel["parcel_ref"],
            variant_id="A",
            origin="ai",
            protected_geoms=protected,
            strict_no_coords=True,
        )
        sf_res = None
        sf_violations = 0
        min_sun = None
        if check_sf:
            bldgs = _extract_massing_buildings(ev.get("features"))
            if bldgs:
                sf_res = solve_sunlight_and_fire(
                    bldgs,
                    context_buildings=ctx_bldgs,
                    parcel_boundary=parcel["geometry"],
                    climate_zone=climate_zone,
                    standard_day=standard_day,
                    is_old_city_renewal=eff_old_city,
                    context_sensitivity_overrides=overrides_map,
                )
                sl = sf_res.get("sunlight") or {}
                fs = sf_res.get("fire_separation") or {}
                off_sl = sf_res.get("offsite_sunlight") or {}
                pad = sf_res.get("fire_rescue_pad") or {}
                sf_violations = (
                    int(sl.get("violation_count") or 0)
                    + int(fs.get("violation_count") or 0)
                    + int(off_sl.get("blocked_count") or 0)
                    + int(pad.get("blocked_count") or 0)
                )
                if sf_res.get("status") == "blocked" and sf_violations == 0:
                    sf_violations = 1
                min_sun = sl.get("min_sunshine_hours")
        mass_violations = len(ev.get("violations") or [])
        if ev.get("status") == "blocked" and mass_violations == 0:
            mass_violations = 1
        return {
            "params": ev.get("params") or params,
            "eval": ev,
            "sunlight_fire": sf_res,
            "mass_violations": mass_violations,
            "sf_violations": sf_violations,
            "total_violations": mass_violations + sf_violations,
            "min_sunshine_hours": min_sun,
        }

    baseline = _eval_candidate(base_params)

    # Deterministic bounded parameter search space
    max_h = conditions.get("max_height_m") or 60.0
    min_sb = float(conditions.get("min_setback_m") or 5.0)
    floor_h = float(base_params.get("floor_height_m") or 3.3)
    max_fl = max(1, min(18, int(max_h // floor_h)))
    base_fl = max(1, min(max_fl, int(base_params.get("main_floors") or 5)))
    floor_choices = sorted({
        max(1, min(max_fl, f))
        for f in (base_fl, max(1, base_fl - 2), max(1, base_fl - 4), 3, 2, 4, 6)
    })
    setback_choices = sorted({round(max(min_sb, sb), 1) for sb in (min_sb, min_sb + 2.0, min_sb + 4.0)})
    cov_cap = float(conditions.get("max_density_pct") or 40.0)
    cov_choices = sorted({round(min(cov_cap - 1.0, c), 1) for c in (22.0, 28.0, 34.0) if c >= 10.0}) or [25.0]
    layouts = [base_params.get("layout_type") or "courtyard", "point_towers", "courtyard", "row_bars"]
    layouts = list(dict.fromkeys(l for l in layouts if l in ("courtyard", "row_bars", "point_towers", "podium_tower")))

    candidates: list[dict[str, Any]] = [baseline]
    seen_keys: set[tuple[Any, ...]] = {
        (
            base_params.get("layout_type"),
            round(float(base_params.get("setback_m") or min_sb), 1),
            int(base_params.get("main_floors") or base_fl),
            round(float(base_params.get("coverage_target_pct") or 30.0), 1),
        )
    }

    for layout in layouts:
        for fl in floor_choices:
            for cov in cov_choices:
                for sb in setback_choices:
                    if len(candidates) >= max_candidates:
                        break
                    sig = (layout, sb, fl, cov)
                    if sig in seen_keys:
                        continue
                    seen_keys.add(sig)
                    cand_p = {
                        **base_params,
                        "layout_type": layout,
                        "setback_m": sb,
                        "podium_floors": min(int(base_params.get("podium_floors") or 2), fl),
                        "main_floors": fl,
                        "stepped_high_floors": min(max_fl, max(fl, fl + (1 if fl <= 4 else 0))),
                        "floor_height_m": min(floor_h, 3.3),
                        "coverage_target_pct": max(10.0, cov),
                        "green_open_ratio_pct": max(
                            float(conditions.get("min_green_ratio_pct") or 35.0),
                            float(base_params.get("green_open_ratio_pct") or 35.0),
                        ),
                    }
                    try:
                        candidates.append(_eval_candidate(cand_p))
                    except Exception:
                        continue
                if len(candidates) >= max_candidates:
                    break
            if len(candidates) >= max_candidates:
                break
        if len(candidates) >= max_candidates:
            break

    def _rank_key(c: dict[str, Any]) -> tuple[Any, ...]:
        m = (c["eval"].get("metrics") or {})
        far = float(m.get("far") or 0.0)
        sun_h = float(c["min_sunshine_hours"]) if is_num(c["min_sunshine_hours"]) else 0.0
        return (
            c["total_violations"],
            c["mass_violations"],
            c["sf_violations"],
            round(abs(far - target_far), 3),
            -round(sun_h, 2),
        )

    best = min(candidates, key=_rank_key)
    all_ok = best["total_violations"] == 0

    # Store as latest massing evaluation so follow-up check_sunlight_and_fire / save_s4_massing_study uses it!
    comp = evaluate_massing_comparison(
        ctx.engine,
        ctx.project_id,
        parcel["geometry"],
        parcel["parcel_ref"],
        parcel["name"],
        raw_conditions,
        best["params"],
        defaults["variant_b"],
        origin="ai",
        protected_geoms=protected,
        auto_repair=False,
        include_rag=False,
        project_dir=ctx.project_dir,
    )
    final_locked_meta = comp.get("locked_conditions_meta") or locked_meta
    receipt_id = make_receipt_id("s4_opt")
    ctx.extra["last_massing_eval"] = {
        "receipt_id": receipt_id,
        "parcel_ref": parcel["parcel_ref"],
        "parcel_name": parcel["name"],
        "parcel_geometry": parcel["geometry"],
        "conditions": comp.get("conditions") or conditions,
        "locked_conditions_meta": final_locked_meta,
        "comparison": comp,
        "selected_variant": "A",
    }

    return {
        "status": "ok" if all_ok else "blocked",
        "reason_code": "OPTIMIZED_COMPLIANT" if all_ok else "NO_FULLY_COMPLIANT_CANDIDATE",
        "receipt_id": receipt_id,
        "parcel_ref": parcel["parcel_ref"],
        "conditions": comp.get("conditions") or conditions,
        "locked_conditions_meta": final_locked_meta,
        "candidates_evaluated": len(candidates),
        "before": {
            "status": baseline["eval"].get("status"),
            "mass_violations": baseline["mass_violations"],
            "sunlight_fire_violations": baseline["sf_violations"],
            "metrics": baseline["eval"].get("metrics"),
            "params": baseline["params"],
        },
        "after": {
            "status": best["eval"].get("status"),
            "mass_violations": best["mass_violations"],
            "sunlight_fire_violations": best["sf_violations"],
            "sunlight_fire_status": (best["sunlight_fire"] or {}).get("status") if best["sunlight_fire"] else None,
            "min_sunshine_hours": best["min_sunshine_hours"],
            "metrics": best["eval"].get("metrics"),
            "params": best["params"],
            "violations": best["eval"].get("violations") or [],
        },
        "best_params": best["params"],
        "best_metrics": best["eval"].get("metrics"),
        "overlay_geojson": best["eval"].get("features"),
    }


def _handle_save_s4_massing_study(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_planning.conditions_ledger import resolve_effective_planning_conditions
    from desktop.backend.harness_s4.engine import (
        MassingStudyStore,
        build_default_massing_variants,
        evaluate_massing_comparison,
    )

    cached = ctx.extra.get("last_massing_eval") if isinstance(ctx.extra.get("last_massing_eval"), dict) else None
    req_pref = args.get("parcel_ref")
    can_use_cache = (
        cached is not None
        and (not req_pref or cached.get("parcel_ref") == req_pref)
        and not args.get("variant_a")
        and not args.get("variant_b")
        and not args.get("conditions")
    )
    if can_use_cache:
        _, cur_locked_meta = resolve_effective_planning_conditions(
            ctx.project_dir,
            ctx.project_id,
            cached.get("conditions"),
        )
        cached_meta = cached.get("locked_conditions_meta") or {}
        if (
            bool(cached_meta.get("locked_active")) != bool(cur_locked_meta.get("locked_active"))
            or cached_meta.get("conditions_digest") != cur_locked_meta.get("conditions_digest")
        ):
            can_use_cache = False

    if can_use_cache and cached is not None:
        parcel_ref = cached["parcel_ref"]
        parcel_name = cached["parcel_name"]
        conditions = cached["conditions"]
        comp = cached["comparison"]
        final_locked_meta = cached.get("locked_conditions_meta") or comp.get("locked_conditions_meta")
    else:
        parcel, protected = _resolve_parcel(ctx, req_pref)
        if parcel is None:
            return {
                "status": "insufficient_data",
                "reason_code": "NO_PARCEL_AVAILABLE",
                "receipt_id": make_receipt_id("s4_save"),
            }
        parcel_ref = parcel["parcel_ref"]
        parcel_name = parcel["name"]
        raw_conditions = {**(parcel.get("defaults") or {}), **(args.get("conditions") or {})}
        eff_conditions, locked_meta = resolve_effective_planning_conditions(
            ctx.project_dir,
            ctx.project_id,
            raw_conditions,
        )
        defaults = build_default_massing_variants(eff_conditions)
        cached_comp = (cached.get("comparison") or {}) if isinstance(cached, dict) else {}
        va = args.get("variant_a") or (cached_comp.get("variant_a") or {}).get("params") or defaults["variant_a"]
        vb = args.get("variant_b") or (cached_comp.get("variant_b") or {}).get("params") or defaults["variant_b"]
        comp = evaluate_massing_comparison(
            ctx.engine,
            ctx.project_id,
            parcel["geometry"],
            parcel_ref,
            parcel_name,
            raw_conditions,
            va,
            vb,
            origin="ai",
            protected_geoms=protected,
            auto_repair=False,
            include_rag=False,
            project_dir=ctx.project_dir,
        )
        conditions = comp.get("conditions") or eff_conditions
        final_locked_meta = comp.get("locked_conditions_meta") or locked_meta
        if (
            isinstance(cached, dict)
            and cached.get("parcel_ref") == parcel_ref
            and not args.get("variant_a")
            and not args.get("variant_b")
            and not args.get("conditions")
        ):
            ctx.extra["last_massing_eval"] = {
                **cached,
                "conditions": conditions,
                "locked_conditions_meta": final_locked_meta,
                "comparison": comp,
            }

    boundary_rev, project_ver = resolve_boundary_meta_ro(ctx)
    selected_variant = "B" if str(args.get("selected_variant") or "A").upper() == "B" else "A"
    store = MassingStudyStore(ctx.project_dir, ctx.project_id)
    begin_tool_commit()
    saved = store.save_study(
        parcel_ref=parcel_ref,
        parcel_name=parcel_name,
        origin="ai",
        conditions=conditions,
        comparison=comp,
        boundary_revision=boundary_rev,
        project_version=project_ver,
        register_tree=bool(args.get("register_tree", True)),
        title=args.get("title"),
        selected_variant=selected_variant,
    )
    return {
        "status": "ok",
        "reason_code": "SAVED_TO_PROPOSALS_DB",
        "receipt_id": str(saved.get("study_id") or make_receipt_id("s4_save")),
        "study_id": saved.get("study_id"),
        "tree_node_id": saved.get("tree_node_id"),
        "parcel_ref": parcel_ref,
        "selected_variant": selected_variant,
        "locked_conditions_meta": final_locked_meta,
        "created_at": saved.get("created_at"),
    }


def _handle_get_adopted_proposals(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    srv = get_mcp_server(ctx)
    mcp_args = {k: v for k, v in args.items() if k in ("project_id", "limit")}
    res = srv._tool_get_adopted_proposals(mcp_args)

    comparison = None
    cmp_ids = args.get("compare_node_ids")
    if isinstance(cmp_ids, list) and len(cmp_ids) == 2:
        try:
            comparison = ProposalTreeStore(ctx.project_dir, ctx.project_id).compare_nodes(str(cmp_ids[0]), str(cmp_ids[1]))
        except StoreError as exc:
            comparison = {"status": "blocked", "reason_code": exc.code}

    return {
        "status": "ok",
        "reason_code": "OK",
        **res,
        "comparison": comparison,
        "receipt_id": make_receipt_id("proposals"),
    }


def _handle_fork_or_rollback_proposal(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args["action"])
    node_id = str(args["node_id"])
    store = ProposalTreeStore(ctx.project_dir, ctx.project_id)
    begin_tool_commit()
    try:
        if action == "fork":
            node = store.fork_node(
                node_id,
                title=str(args.get("title") or ""),
                branch_label=args.get("branch_label"),
                notes=str(args.get("notes") or ""),
            )
        else:
            node = store.rollback_node(node_id, title=args.get("title"))
    except StoreError as exc:
        return {
            "status": "blocked",
            "reason_code": exc.code,
            "action": action,
            "source_node_id": node_id,
            "receipt_id": make_receipt_id("tree_op"),
        }

    return {
        "status": "ok",
        "reason_code": "OK",
        "action": action,
        "source_node_id": node_id,
        "new_node_id": node.get("node_id"),
        "title": node.get("title"),
        "branch_label": node.get("branch_label"),
        "node_status": node.get("status"),
        "receipt_id": str(node.get("node_id") or make_receipt_id("tree_op")),
    }


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_EDITING_MASSING)

    registry.register_tool(
        ToolDef(
            name="run_spatial_op_preview",
            pack_id=PACK_EDITING_MASSING.pack_id,
            title="运行空间几何运算预览",
            description="基于语义要素编号（无手写坐标）执行量测、缓冲、多边形合并、轴线分割或用地分类预览，绝不修改 workspace.duckdb。",
            input_schema={
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["measure", "buffer", "merge_polygons", "split_polygon", "reclassify"]},
                    "layer": {"type": "string", "enum": ["plots", "buildings", "roads", "landuse", "boundary", "fused_plots"]},
                    "target_refs": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "maxItems": 50,
                    },
                    "distance_m": {"type": "number", "minimum": 0.5, "maximum": 1000.0},
                    "cap_style": {"type": "string", "enum": ["round", "flat", "square"]},
                    "dissolve": {"type": "boolean"},
                    "split_axis": {"type": "string", "enum": ["horizontal", "vertical"]},
                    "target_landuse": {"type": "string", "minLength": 1, "maxLength": 32},
                },
                "required": ["op"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_run_spatial_op_preview,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_s4_massing",
            pack_id=PACK_EDITING_MASSING.pack_id,
            title="评估 S4 参数化 3D 体块方案",
            description="在本地投影坐标系内依据控规条件与参数化布局生成 A/B 对比 3D 体块，并核验容积率、建筑密度、限高、退线与绿地率。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "conditions": {"type": "object"},
                    "variant_a": {"type": "object"},
                    "variant_b": {"type": "object"},
                    "auto_repair": {"type": "boolean"},
                    "include_rag": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="massing_study",
            handler=_handle_evaluate_s4_massing,
        )
    )

    registry.register_tool(
        ToolDef(
            name="optimize_s4_massing_params",
            pack_id=PACK_EDITING_MASSING.pack_id,
            title="确定性优化 S4 体块参数",
            description="在退线、层数、覆盖率与布局形态的有界参数空间内执行确定性搜索，自动修复容积率、日照与消防间距违规。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "conditions": {"type": "object"},
                    "initial_params": {"type": "object"},
                    "check_sunlight_fire": {"type": "boolean"},
                    "target_far": {"type": "number", "minimum": 0.1, "maximum": 15.0},
                    "climate_zone": {"type": "string", "minLength": 1, "maxLength": 32},
                    "standard_day": {"type": "string", "enum": ["great_cold", "winter_solstice"]},
                    "max_candidates": {"type": "integer", "minimum": 4, "maximum": 48},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="massing_study",
            handler=_handle_optimize_s4_massing_params,
        )
    )

    registry.register_tool(
        ToolDef(
            name="save_s4_massing_study",
            pack_id=PACK_EDITING_MASSING.pack_id,
            title="保存 S4 体块方案至方案库",
            description="将已核验的 S4 体块方案持久化至 harness-proposals.duckdb 并注册方案树节点（绝不写入 workspace.duckdb）。",
            input_schema={
                "type": "object",
                "properties": {
                    "parcel_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "selected_variant": {"type": "string", "enum": ["A", "B"]},
                    "conditions": {"type": "object"},
                    "variant_a": {"type": "object"},
                    "variant_b": {"type": "object"},
                    "register_tree": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            skill_gate="massing_study",
            handler=_handle_save_s4_massing_study,
        )
    )

    # Exact MCP parity tool #3 (+ optional compare_node_ids)
    registry.register_tool(
        ToolDef(
            name="get_adopted_proposals",
            pack_id=PACK_EDITING_MASSING.pack_id,
            title="读取已采纳方案与版本比选",
            description=(
                "Read-only: read saved proposal tree nodes, massing studies, and negotiation matrices from "
                "harness-proposals.duckdb, with optional same-baseline node diff (exact Read-Only MCP parity)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    "compare_node_ids": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_get_adopted_proposals,
        )
    )

    registry.register_tool(
        ToolDef(
            name="fork_or_rollback_proposal",
            pack_id=PACK_EDITING_MASSING.pack_id,
            title="分叉或回滚方案树节点",
            description="在 harness-proposals.duckdb 的 ProposalTreeStore 中非破坏性地创建分支（fork）或回滚至历史节点（rollback）。",
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["fork", "rollback"]},
                    "node_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "branch_label": {"type": "string", "minLength": 1, "maxLength": 60},
                    "notes": {"type": "string", "maxLength": 400},
                },
                "required": ["action", "node_id"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_fork_or_rollback_proposal,
        )
    )
