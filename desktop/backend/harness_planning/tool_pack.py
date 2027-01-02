"""L6-A Extension Pack (`pack_global_regulations`, 5 Schema-Verified Tools).

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.

5 Tools (all `additionalProperties: False`):
1. `list_global_regulation_packs` (`read_only`)
2. `evaluate_global_zoning_envelope` (`read_only`)
3. `inspect_statutory_planning_conditions` (`read_only` — STRICTLY read/interpret only, ZERO writes!)
4. `compare_dual_track_sunlight_audit` (`read_only` — Track-1 2.5D + optional Track-2 3D reconciliation)
5. `tag_context_building_sensitivity` (`proposal_write` — `context_building_overrides` ONLY)

HARD SECURITY INVARIANT:
- ZERO tool in this pack (or anywhere in `ToolRegistry`) may lock, edit, save, or unlock
  `planning_conditions_ledger`. Upper-level planning conditions are strictly Human-UI-locked.
- `workspace.duckdb` and `project-materials.duckdb` are strictly READ-ONLY.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

from shapely import force_2d
from shapely.geometry import shape
from shapely.ops import unary_union

from desktop.backend.harness_core.tool_packs import (
    is_num,
    make_receipt_id,
    open_workspace_ro,
    read_layer_features_ro,
    safe_json_loads,
)
from desktop.backend.harness_core.tool_packs.statutory import _extract_buildings_for_solver, _height_method
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_planning.conditions_ledger import (
    ContextBuildingOverrideStore,
    PlanningConditionsLedgerStore,
    expand_context_overrides_map,
    extract_conditions_from_project_materials,
    resolve_effective_planning_conditions,
)
from desktop.backend.harness_planning.local_regulations import (
    LocalRegulationProfileStore,
    evaluate_global_regulations,
    list_global_regulation_packs,
    recommend_global_pack,
)
from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
from desktop.backend.harness_s5.readonly_mcp import _main_tables

PACK_GLOBAL_REGULATIONS = ToolPack(
    pack_id="pack_global_regulations",
    title="全球规划法系与上位条件解读",
    description=(
        "支持全球 12 套本地化法定/区划规则包与 9 大动态几何算子校核、上位《规划条件》只读解读（禁止私自锁定或改写）、"
        "双轨（2.5D 扫描 vs 真 3D 光追）场内外日照不恶化终审对比，以及周边客体建筑敏感度提案标注。"
    ),
    default_loaded_for_modes=(),
)


def _load_workspace_context_buildings_ro(
    ctx: ToolContext,
    *,
    exclude_ids: set[str] | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Read surrounding existing buildings strictly read-only from `workspace.duckdb` as `context`."""
    excluded = set(exclude_ids or ())
    feats, _ = read_layer_features_ro(ctx, "buildings", limit=limit)
    out: list[dict[str, Any]] = []
    for f in feats:
        g = f.get("geometry")
        if not isinstance(g, dict) or g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        raw_id = str(f.get("id") or "").strip()
        if not raw_id:
            continue
        bid = raw_id if raw_id.startswith("ws_bldg_") else f"ws_bldg_{raw_id}"
        if bid in excluded or raw_id in excluded:
            continue
        props = f.get("properties") or {}
        h = props.get("height_m") or props.get("height")
        fl = props.get("floors") if props.get("floors") is not None else props.get("floor")
        height_m = (
            float(h)
            if (is_num(h) and float(h) > 0)
            else (float(fl) * 3.0 if (is_num(fl) and float(fl) > 0) else 12.0)
        )
        floors = int(round(float(fl))) if (is_num(fl) and float(fl) > 0) else max(1, int(round(height_m / 3.0)))
        out.append({
            "building_id": bid,
            "name": str(props.get("name") or f"现状建筑 {raw_id}"),
            "geometry": g,
            "height_m": round(height_m, 3),
            "height_method": _height_method(props, h, fl, floor_step="floors_x_3m"),
            "floors": floors,
            "role": "context",
            "use_verified": False,
        })
    return out


def _resolve_site_centroid_and_codes_ro(
    ctx: ToolContext,
    *,
    fallback_geoms: list[dict[str, Any]] | None = None,
) -> tuple[float | None, float | None, str | None, str | None]:
    """Strictly read-only lookup of (lon, lat, province_code, country_code)."""
    lon: float | None = None
    lat: float | None = None
    province_code: str | None = None
    country_code: str | None = None

    geoms = []
    for raw_g in fallback_geoms or []:
        if not isinstance(raw_g, dict):
            continue
        try:
            g = force_2d(shape(raw_g))
            if not g.is_empty and g.is_valid:
                geoms.append(g)
        except Exception:
            continue

    if not geoms:
        for tbl in ("boundary", "plots", "buildings"):
            feats, _ = read_layer_features_ro(ctx, tbl, limit=25)
            for f in feats:
                gj = f.get("geometry")
                if not isinstance(gj, dict):
                    continue
                try:
                    g = force_2d(shape(gj))
                    if not g.is_empty and g.is_valid:
                        geoms.append(g)
                except Exception:
                    continue
            if geoms:
                break

    if geoms:
        try:
            c = unary_union(geoms).centroid
            if math.isfinite(c.x) and math.isfinite(c.y):
                lon = float(c.x)
                lat = float(c.y)
        except Exception:
            pass

    with open_workspace_ro(ctx) as (db, _src):
        if db is not None and "stage_bus" in _main_tables(db):
            try:
                rows = db.execute(
                    "SELECT payload_json FROM stage_bus WHERE stage_code='00' AND key IN ('site_info', 'project_info') LIMIT 4"
                ).fetchall()
                for (raw_p,) in rows:
                    parsed = safe_json_loads(raw_p, {})
                    if not isinstance(parsed, dict):
                        continue
                    if not province_code:
                        pc = parsed.get("province_code") or parsed.get("adcode")
                        if pc is not None and str(pc).strip():
                            province_code = str(pc).strip()
                    if not country_code:
                        cc = parsed.get("country_code")
                        if cc is not None and str(cc).strip():
                            country_code = str(cc).strip().upper()
            except Exception:
                pass

    return lon, lat, province_code, country_code


def _handle_list_global_regulation_packs(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    all_packs = list_global_regulation_packs()
    include_params = bool(args.get("include_parameters", False))

    profile: dict[str, Any] | None = None
    if ctx.project_dir and Path(ctx.project_dir).exists():
        try:
            profile = LocalRegulationProfileStore(ctx.project_dir, ctx.project_id).get_profile()
        except Exception:
            profile = None

    ws_lon, ws_lat, ws_pcode, ws_ccode = _resolve_site_centroid_and_codes_ro(ctx)
    if ws_lon is not None and ws_lat is not None and not (-180.0 <= ws_lon <= 180.0 and -90.0 <= ws_lat <= 90.0):
        ws_lon, ws_lat = None, None
    lon = float(args["lon"]) if is_num(args.get("lon")) else ws_lon
    lat = float(args["lat"]) if is_num(args.get("lat")) else ws_lat
    if lon is not None and lat is not None and not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        lon, lat = None, None
    province_code = str(args["province_code"]).strip() if args.get("province_code") else ws_pcode
    country_code = str(args["country_code"]).strip().upper() if args.get("country_code") else ws_ccode

    recommended: dict[str, Any] | None = None
    if lon is not None and lat is not None:
        recommended = recommend_global_pack(lon, lat, province_code=province_code, country_code=country_code)
    elif province_code or country_code:
        # Use neutral dummy coordinates only for explicit code lookup; keep site_latitude_deg=None!
        recommended = recommend_global_pack(116.4, 39.9, province_code=province_code, country_code=country_code)
        recommended["lon"] = None
        recommended["lat"] = None

    recommended_pack_id = (
        str(recommended["pack_id"])
        if isinstance(recommended, dict) and recommended.get("pack_id")
        else (str(profile["pack_id"]) if isinstance(profile, dict) else "cn_east_yangtze")
    )
    active_pack_id = str(profile["pack_id"]) if isinstance(profile, dict) else recommended_pack_id

    packs_view: list[dict[str, Any]] = []
    for p in all_packs:
        entry = {
            "pack_id": p["pack_id"],
            "title_zh": p["title_zh"],
            "title_en": p["title_en"],
            "jurisdiction_family": p["jurisdiction_family"],
            "hemisphere_default": p["hemisphere_default"],
            "representative_cities": p["representative_cities"],
            "source_standards": p["source_standards"],
            "solar": p["solar"],
        }
        if include_params:
            entry["parameters"] = p["parameters"]
        packs_view.append(entry)

    return {
        "status": "ok",
        "reason_code": "OK",
        "project_id": ctx.project_id,
        "pack_count": len(packs_view),
        "active_pack_id": active_pack_id,
        "recommended_pack_id": recommended_pack_id,
        "hemisphere": recommended.get("hemisphere") if (isinstance(recommended, dict) and lat is not None) else None,
        "site_latitude_deg": round(lat, 5) if lat is not None else None,
        "active_profile": (
            {
                "pack_id": profile["pack_id"],
                "custom_overrides": profile.get("custom_overrides") or {},
                "updated_at": profile.get("updated_at"),
            }
            if isinstance(profile, dict)
            else None
        ),
        "recommendation": recommended,
        "packs": packs_view,
        "receipt_id": make_receipt_id("reg_packs"),
    }


def _handle_evaluate_global_zoning_envelope(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    source = str(args.get("source") or "last_massing")
    buildings, parcel_boundary = _extract_buildings_for_solver(
        ctx,
        source=source,
        study_id=args.get("study_id"),
        selected_variant=str(args.get("selected_variant") or "A"),
    )

    profile: dict[str, Any] | None = None
    if ctx.project_dir and Path(ctx.project_dir).exists():
        try:
            profile = LocalRegulationProfileStore(ctx.project_dir, ctx.project_id).get_profile()
        except Exception:
            profile = None

    fallback_geoms = []
    if isinstance(parcel_boundary, dict):
        fallback_geoms.append(parcel_boundary)
    for b in buildings[:5]:
        if isinstance(b.get("geometry"), dict):
            fallback_geoms.append(b["geometry"])
    lon, lat, pcode, ccode = _resolve_site_centroid_and_codes_ro(ctx, fallback_geoms=fallback_geoms)
    if lon is not None and lat is not None and not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        lon, lat = None, None

    if args.get("pack_id"):
        resolved_pack_id = str(args["pack_id"]).strip()
    elif isinstance(profile, dict) and profile.get("pack_id"):
        resolved_pack_id = str(profile["pack_id"])
    elif lon is not None and lat is not None:
        resolved_pack_id = str(recommend_global_pack(lon, lat, province_code=pcode, country_code=ccode)["pack_id"])
    elif pcode or ccode:
        resolved_pack_id = str(recommend_global_pack(116.4, 39.9, province_code=pcode, country_code=ccode)["pack_id"])
    else:
        resolved_pack_id = "cn_east_yangtze"

    if not buildings and parcel_boundary is None:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_GEOMETRY_FOR_GLOBAL_REGULATIONS",
            "message": "未找到可校核的体块或地块红线几何（请先运行 evaluate_s4_massing 或导入地块/建筑图层）。",
            "pack_id": resolved_pack_id,
            "receipt_id": make_receipt_id("global_reg"),
        }

    road_feats, _ = read_layer_features_ro(ctx, "roads", limit=200)
    roads = [f["geometry"] for f in road_feats if isinstance(f.get("geometry"), dict)]
    water_feats, _ = read_layer_features_ro(ctx, "water", limit=100)
    water_geoms = [f["geometry"] for f in water_feats if isinstance(f.get("geometry"), dict)]

    open_spaces: list[dict[str, Any]] = []
    for os_tbl in ("open_spaces", "green", "parks"):
        os_feats, _ = read_layer_features_ro(ctx, os_tbl, limit=100)
        for f in os_feats:
            g = f.get("geometry")
            if isinstance(g, dict) and g.get("type") in ("Polygon", "MultiPolygon"):
                open_spaces.append(g)
        if open_spaces:
            break

    slope_geoms: list[dict[str, Any]] = []
    for sl_tbl in ("slope_geoms", "slopes", "steep_slopes"):
        sl_feats, _ = read_layer_features_ro(ctx, sl_tbl, limit=100)
        for f in sl_feats:
            if isinstance(f.get("geometry"), dict):
                slope_geoms.append(f)
        if slope_geoms:
            break

    merged_overrides: dict[str, Any] = {}
    if isinstance(profile, dict) and profile.get("pack_id") == resolved_pack_id:
        if isinstance(profile.get("custom_overrides"), dict):
            merged_overrides.update(profile["custom_overrides"])
    if isinstance(args.get("custom_overrides"), dict):
        merged_overrides.update(args["custom_overrides"])

    res = evaluate_global_regulations(
        pack_id=resolved_pack_id,
        parcel_boundary=parcel_boundary,
        buildings=buildings,
        roads=roads or None,
        water_geoms=water_geoms or None,
        slope_geoms=slope_geoms or None,
        open_spaces=open_spaces or None,
        front_road_width_m=args.get("front_road_width_m"),
        surface_areas_m2=args.get("surface_areas_m2"),
        exempt_gfa_m2=args.get("exempt_gfa_m2"),
        pops_area_m2=args.get("pops_area_m2"),
        arcade_frontage_ratio_pct=args.get("arcade_frontage_ratio_pct"),
        slope_height_m=args.get("slope_height_m"),
        custom_overrides=merged_overrides or None,
        folder=ctx.project_dir,
        project_id=ctx.project_id,
    )

    summary = dict(res.get("summary") or {})
    summary.setdefault("total", int(summary.get("total_operators", len(res.get("operator_results") or []))))
    summary.setdefault("ok", int(summary.get("ok_count", 0)))
    summary.setdefault("blocked", int(summary.get("blocked_count", 0)))
    summary.setdefault("insufficient_data", int(summary.get("insufficient_data_count", 0)))

    return {
        "status": res["status"],
        "reason_code": res["reason_code"],
        "operator_rev": res["operator_rev"],
        "pack_id": res["pack_id"],
        "pack_title_zh": res["pack_title_zh"],
        "pack_title_en": res["pack_title_en"],
        "jurisdiction_family": res["jurisdiction_family"],
        "hemisphere": res["hemisphere"],
        "site_latitude_deg": res["site_latitude_deg"],
        "analysis_crs": res["analysis_crs"],
        "summary": summary,
        "operator_results": res["operator_results"],
        "locked_conditions_meta": res["locked_conditions_meta"],
        "overlay_geojson": res.get("overlay_geojson"),
        "disclaimer": res["disclaimer"],
        "receipt_id": make_receipt_id("global_reg"),
    }


def _handle_inspect_statutory_planning_conditions(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """STRICTLY READ & INTERPRET ONLY. Never writes drafts, locks, or unlocks to planning_conditions_ledger."""
    state: dict[str, Any] = {
        "project_id": ctx.project_id,
        "locked": None,
        "latest_draft": None,
        "history_count": 0,
    }
    overrides: list[dict[str, Any]] = []
    if ctx.project_dir and Path(ctx.project_dir).exists():
        state = PlanningConditionsLedgerStore(ctx.project_dir, ctx.project_id).get_state()
        overrides = ContextBuildingOverrideStore(ctx.project_dir, ctx.project_id).list_overrides()

    material_preview: dict[str, Any] | None = None
    if bool(args.get("include_material_preview", False)):
        if ctx.engine is not None:
            material_preview = extract_conditions_from_project_materials(
                ctx.engine,
                ctx.project_id,
                material_ids=args.get("material_ids"),
            )
        else:
            material_preview = {
                "status": "insufficient_data",
                "reason_code": "NO_ENGINE_CONTEXT",
                "outbound_bytes": 0,
                "scanned_materials": 0,
                "matched_field_count": 0,
                "conditions": {},
                "provenance": [],
            }

    return {
        "status": "ok",
        "reason_code": "OK",
        "project_id": ctx.project_id,
        "read_only_enforced": True,
        "human_lock_required_note": "上位《规划条件》仅支持规划师在界面人工审定并锁定；后端智能体严格只读解读，禁止私自写入草案、锁定或解锁。",
        "locked": state["locked"],
        "latest_draft": state["latest_draft"],
        "history_count": state["history_count"],
        "context_overrides": overrides,
        "material_preview": material_preview,
        "outbound_bytes": 0,
        "receipt_id": make_receipt_id("cond_inspect"),
    }


def _load_existing_scene_ro(ctx: ToolContext, scene_id: str | None) -> dict[str, Any] | None:
    """Strictly read-only lookup of an existing L5-B SceneIR (NEVER mutates or creates scenes)."""
    if not ctx.project_dir or not Path(ctx.project_dir).exists():
        return None
    try:
        from desktop.backend.harness_modeling.scene_ir import SceneIRStore

        store = SceneIRStore(ctx.project_dir, ctx.project_id)
        target_id = str(scene_id or ctx.extra.get("last_scene_id") or "").strip()
        if target_id:
            loaded = store.get_scene(target_id)
            if isinstance(loaded, dict):
                return loaded
            if scene_id:
                return None
        recent = store.list_scenes(limit=1)
        if recent:
            loaded = store.get_scene(str(recent[0]["scene_id"]))
            if isinstance(loaded, dict):
                return loaded
    except Exception:
        return None
    return None


def _apply_context_overrides_to_scene_copy(
    scene_ir: dict[str, Any],
    overrides_map: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], set[str]]:
    """Deep-copy `scene_ir` and overlay verified context sensitivity overrides onto `role == 'existing'` buildings."""
    scene_copy = copy.deepcopy(scene_ir)
    exempt_scene_bids: set[str] = set()
    if not overrides_map:
        return scene_copy, exempt_scene_bids

    for b in scene_copy.get("buildings") or []:
        if not isinstance(b, dict):
            continue
        if str(b.get("role") or "").strip().lower() != "existing":
            continue
        raw_bid = str(b.get("building_id") or "").strip()
        if not raw_bid:
            continue
        cand_keys = [raw_bid]
        if raw_bid.startswith("ex_"):
            bare = raw_bid[len("ex_") :]
            if bare:
                cand_keys.extend([f"ws_bldg_{bare}", bare])
        elif raw_bid.startswith("ws_bldg_"):
            bare = raw_bid[len("ws_bldg_") :]
            if bare:
                cand_keys.extend([bare, f"ex_{bare}"])
        else:
            cand_keys.extend([f"ws_bldg_{raw_bid}", f"ex_{raw_bid}"])

        matched_ov = next((overrides_map[k] for k in cand_keys if k in overrides_map), None)
        if not isinstance(matched_ov, dict):
            continue
        sens = str(matched_ov.get("sensitivity") or "").strip().lower()
        if sens:
            b["sensitivity"] = sens
            b["is_residential"] = sens != "commercial_exempt"
            if sens == "commercial_exempt":
                exempt_scene_bids.add(raw_bid)
    return scene_copy, exempt_scene_bids


def _canonicalize_track2_for_compare(
    track1: dict[str, Any],
    track2_raw: dict[str, Any],
    exempt_scene_bids: set[str],
) -> dict[str, Any]:
    """Align Track-2 SceneIR building IDs (`prop_<ref>`, `ex_<id>`) strictly within scope and filter exempt context rows."""
    t1_onsite_ids = {
        str(r.get("building_id") or "").strip()
        for r in ((track1.get("sunlight") or {}).get("buildings") or [])
        if isinstance(r, dict) and r.get("building_id")
    }
    t1_offsite_ids = {
        str(r.get("building_id") or "").strip()
        for r in ((track1.get("offsite_sunlight") or {}).get("buildings") or [])
        if isinstance(r, dict) and r.get("building_id")
    }

    def _candidate_bids(raw_bid: str) -> list[str]:
        cands = [raw_bid]
        if raw_bid.startswith("prop_"):
            stripped = raw_bid[len("prop_") :]
            if stripped:
                cands.append(stripped)
        if raw_bid.startswith("ex_"):
            bare = raw_bid[len("ex_") :]
            if bare:
                cands.extend([f"ws_bldg_{bare}", bare])
        elif raw_bid.startswith("ws_bldg_"):
            bare = raw_bid[len("ws_bldg_") :]
            if bare:
                cands.extend([bare, f"ex_{bare}"])
        elif not raw_bid.startswith("prop_"):
            cands.extend([f"ws_bldg_{raw_bid}", f"prop_{raw_bid}"])
        return list(dict.fromkeys(c for c in cands if c))

    def _resolve_scope_bid(
        raw_bid: str,
        *,
        target_ids: set[str],
        other_scope_ids: set[str],
        used_ids: set[str],
        disambig_prefix: str,
    ) -> str:
        for cand in _candidate_bids(raw_bid):
            if cand in target_ids and cand not in used_ids:
                used_ids.add(cand)
                return cand
        if raw_bid not in other_scope_ids and raw_bid not in target_ids and raw_bid not in used_ids:
            used_ids.add(raw_bid)
            return raw_bid
        cand_dis = f"{disambig_prefix}_{raw_bid}"
        idx = 2
        while cand_dis in other_scope_ids or cand_dis in target_ids or cand_dis in used_ids:
            cand_dis = f"{disambig_prefix}_{raw_bid}_{idx}"
            idx += 1
        used_ids.add(cand_dis)
        return cand_dis

    used_onsite: set[str] = set()
    used_offsite: set[str] = set()

    norm = dict(track2_raw)
    sun3d = dict(track2_raw.get("sunlight_3d") or {})
    sun_rows_out: list[dict[str, Any]] = []
    for row in sun3d.get("buildings") or []:
        if not isinstance(row, dict):
            continue
        raw_bid = str(row.get("building_id") or "").strip()
        if not raw_bid:
            sun_rows_out.append(dict(row))
            continue
        mapped = _resolve_scope_bid(
            raw_bid,
            target_ids=t1_onsite_ids,
            other_scope_ids=t1_offsite_ids,
            used_ids=used_onsite,
            disambig_prefix="onsite3d",
        )
        sun_rows_out.append({**row, "building_id": mapped})
    sun3d["buildings"] = sun_rows_out
    norm["sunlight_3d"] = sun3d

    off3d = dict(track2_raw.get("offsite_sunlight_3d") or {})
    off_rows_in = off3d.get("buildings") or []
    off_rows_out: list[dict[str, Any]] = []
    filtered_any = False
    for row in off_rows_in:
        if not isinstance(row, dict):
            continue
        raw_bid = str(row.get("building_id") or "").strip()
        if raw_bid in exempt_scene_bids:
            filtered_any = True
            continue
        if not raw_bid:
            off_rows_out.append(dict(row))
            continue
        mapped = _resolve_scope_bid(
            raw_bid,
            target_ids=t1_offsite_ids,
            other_scope_ids=t1_onsite_ids,
            used_ids=used_offsite,
            disambig_prefix="offsite3d",
        )
        off_rows_out.append({**row, "building_id": mapped})
    off3d["buildings"] = off_rows_out
    if filtered_any:
        impacted = sum(
            1
            for r in off_rows_out
            if is_num(r.get("delta_hours")) and float(r["delta_hours"]) < -1e-6
        )
        blocked = sum(1 for r in off_rows_out if r.get("status") == "blocked")
        off3d["checked_count"] = len(off_rows_out)
        off3d["impacted_count"] = impacted
        off3d["blocked_count"] = blocked
        off3d["status"] = "blocked" if blocked > 0 else ("ok" if off_rows_out else "not_applicable")
        if (
            norm.get("status") == "blocked"
            and norm.get("reason_code") == "OFFSITE_SUNLIGHT_3D_WORSENED"
            and blocked == 0
        ):
            norm["status"] = "ok"
            norm["reason_code"] = "OK"
    norm["offsite_sunlight_3d"] = off3d
    return norm


def _handle_compare_dual_track_sunlight_audit(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    source = str(args.get("source") or "last_massing")
    proposed, parcel_boundary = _extract_buildings_for_solver(
        ctx,
        source=source,
        study_id=args.get("study_id"),
        selected_variant=str(args.get("selected_variant") or "A"),
    )
    if not proposed:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_BUILDINGS_FOR_DUAL_TRACK_SUNLIGHT",
            "message": "未找到可校核的体块或建筑几何（请先运行 evaluate_s4_massing 或导入建筑图层）。",
            "receipt_id": make_receipt_id("dual_sun"),
        }

    prop_ids: set[str] = set()
    for b in proposed:
        bid = str(b.get("building_id") or b.get("id") or "").strip()
        if bid:
            prop_ids.add(bid)
            if bid.startswith("ws_bldg_"):
                prop_ids.add(bid[len("ws_bldg_") :])
            else:
                prop_ids.add(f"ws_bldg_{bid}")

    context_buildings = _load_workspace_context_buildings_ro(ctx, exclude_ids=prop_ids, limit=200)

    raw_overrides: dict[str, dict[str, Any]] = {}
    if ctx.project_dir and Path(ctx.project_dir).exists():
        raw_overrides = ContextBuildingOverrideStore(ctx.project_dir, ctx.project_id).get_overrides_map()
    overrides_map = expand_context_overrides_map(raw_overrides)

    caller_cond: dict[str, Any] = {}
    if args.get("is_old_city_renewal") is not None:
        caller_cond["is_old_city_renewal"] = bool(args["is_old_city_renewal"])
    eff_cond, locked_meta = resolve_effective_planning_conditions(ctx.project_dir, ctx.project_id, caller_cond)
    eff_old_city = bool(eff_cond.get("is_old_city_renewal"))

    step_minutes = int(args.get("step_minutes", 15))
    track1 = solve_sunlight_and_fire(
        proposed,
        context_buildings=context_buildings,
        parcel_boundary=parcel_boundary,
        standard_day=args.get("standard_day"),
        climate_zone=args.get("climate_zone"),
        required_hours=args.get("required_hours"),
        step_minutes=step_minutes,
        untagged_context_policy=str(args.get("untagged_context_policy") or "conservative_residential"),
        is_old_city_renewal=eff_old_city,
        check_offsite_impact=True,
        check_fire_rescue_pad=True,
        context_sensitivity_overrides=overrides_map,
    )
    track1["locked_conditions_meta"] = locked_meta

    track2_compact: dict[str, Any] | None = None
    comparison: dict[str, Any] = {
        "status": "insufficient_data",
        "matched_building_count": 0,
        "max_abs_diff_hours": None,
        "verdict_agreement": None,
        "discrepancies": [],
        "summary": "当前工程尚未构建 L5-B 三维场景 IR，本次仅完成 Track-1（2.5D 扫描）场内外日照与消防登高场地校核。",
    }
    scene_ir = _load_existing_scene_ro(ctx, args.get("scene_id"))
    if isinstance(scene_ir, dict) and scene_ir.get("buildings"):
        from desktop.backend.harness_modeling.mesh_3d import (
            compare_25d_vs_3d_sunlight,
            raytrace_scene_3d,
        )

        scene_copy, exempt_scene_bids = _apply_context_overrides_to_scene_copy(scene_ir, overrides_map)
        track2_raw = raytrace_scene_3d(
            scene_copy,
            standard_day=track1["standard_day"],
            step_minutes=step_minutes,
            required_hours=track1["required_hours"],
            svf_grid_step_m=25.0,
        )
        track2_aligned = _canonicalize_track2_for_compare(track1, track2_raw, exempt_scene_bids)
        comparison = compare_25d_vs_3d_sunlight(
            track1,
            track2_aligned,
            tolerance_hours=float(args.get("tolerance_hours", 0.5)),
        )
        track2_compact = {
            "scene_id": str(scene_ir.get("scene_id") or ""),
            "status": track2_aligned.get("status"),
            "reason_code": track2_aligned.get("reason_code"),
            "standard_day": track2_aligned.get("standard_day"),
            "required_hours": track2_aligned.get("required_hours"),
            "sunlight_3d": track2_aligned.get("sunlight_3d"),
            "offsite_sunlight_3d": track2_aligned.get("offsite_sunlight_3d"),
        }

    track1_compact = {
        "status": track1["status"],
        "reason_code": track1["reason_code"],
        "standard_day": track1["standard_day"],
        "required_hours": track1["required_hours"],
        "site_latitude_deg": track1["site_latitude_deg"],
        "hemisphere": track1.get("hemisphere"),
        "old_city_relaxation_applied": track1.get("old_city_relaxation_applied", False),
        "noon_solar_altitude_deg": track1.get("noon_solar_altitude_deg"),
        "noon_shadow_factor": track1.get("noon_shadow_factor"),
        "sunlight": {k: v for k, v in (track1.get("sunlight") or {}).items() if k != "shadow_geojson"},
        "assumptions": track1.get("assumptions"),
        "offsite_sunlight": track1.get("offsite_sunlight"),
        "fire_separation": {k: v for k, v in (track1.get("fire_separation") or {}).items() if k != "conflict_geojson"},
        "fire_lane": track1.get("fire_lane"),
        "fire_rescue_pad": {k: v for k, v in (track1.get("fire_rescue_pad") or {}).items() if k != "pad_geojson"},
    }

    if track1["status"] == "blocked" or (track2_compact and track2_compact.get("status") == "blocked"):
        overall_status = "blocked"
        overall_reason = track1["reason_code"] if track1["status"] == "blocked" else "TRACK2_3D_SUNLIGHT_BLOCKED"
    elif comparison.get("status") == "discrepancy":
        overall_status = "blocked"
        overall_reason = "DUAL_TRACK_VERDICT_DISCREPANCY"
    elif track1["status"] == "insufficient_data":
        overall_status = "insufficient_data"
        overall_reason = track1["reason_code"]
    else:
        overall_status = "ok"
        overall_reason = "OK" if track2_compact is not None else "TRACK1_ONLY_NO_SCENE_IR"

    return {
        "status": overall_status,
        "reason_code": overall_reason,
        "standard_day": track1["standard_day"],
        "required_hours": track1["required_hours"],
        "min_sunshine_hours": (track1.get("sunlight") or {}).get("min_sunshine_hours"),
        "locked_conditions_meta": locked_meta,
        "locked_min_setback_m": eff_cond.get("min_setback_m"),
        "track1_25d": track1_compact,
        "track2_3d": track2_compact,
        "comparison": comparison,
        "overlay_geojson": track1.get("overlay_geojson"),
        "disclaimer": track1.get("disclaimer"),
        "receipt_id": make_receipt_id("dual_sun"),
    }


def _handle_tag_context_building_sensitivity(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Upsert context building sensitivity overrides strictly in `harness-proposals.duckdb`."""
    overrides_in = list(args.get("overrides") or [])
    store = ContextBuildingOverrideStore(ctx.project_dir, ctx.project_id)
    updated_all = store.upsert_overrides(overrides_in, verified_by="agent_proposal_approved")
    return {
        "status": "ok",
        "reason_code": "OK",
        "project_id": ctx.project_id,
        "updated_count": len(overrides_in),
        "verified_by": "agent_proposal_approved",
        "context_overrides": updated_all,
        "receipt_id": make_receipt_id("ctx_override"),
    }


def register(registry: ToolRegistry) -> None:
    """Register `pack_global_regulations` with EXACTLY 5 schema-verified tools (ZERO ledger lock/write tools)."""
    registry.register_pack(PACK_GLOBAL_REGULATIONS)

    registry.register_tool(
        ToolDef(
            name="list_global_regulation_packs",
            pack_id=PACK_GLOBAL_REGULATIONS.pack_id,
            title="列出全球 12 套规划法系规则包并自动推荐",
            description="列出全球 12 套本地化法定/区划规则包，查询当前工程已保存配置，并基于场地经纬度或行政区划代码推荐适配规则包。",
            input_schema={
                "type": "object",
                "properties": {
                    "lon": {"type": "number", "minimum": -180.0, "maximum": 180.0},
                    "lat": {"type": "number", "minimum": -90.0, "maximum": 90.0},
                    "province_code": {"type": "string", "minLength": 2, "maxLength": 16},
                    "country_code": {"type": "string", "minLength": 2, "maxLength": 8},
                    "include_parameters": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_list_global_regulation_packs,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_global_zoning_envelope",
            pack_id=PACK_GLOBAL_REGULATIONS.pack_id,
            title="校核全球规划法系 9 大几何算子包络",
            description="基于当前工程适用全球规则包及人工锁定的上位规划条件，运行 OP1–OP9 退线、斜线包络、间距、面宽通透、贴线率、塔楼/路宽容积率、日影与 BAF/奖励核算。",
            input_schema={
                "type": "object",
                "properties": {
                    "pack_id": {"type": "string", "minLength": 2, "maxLength": 64},
                    "source": {"type": "string", "enum": ["last_massing", "workspace_buildings", "saved_study"]},
                    "study_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "selected_variant": {"type": "string", "enum": ["A", "B"]},
                    "front_road_width_m": {"type": "number", "minimum": 1.0, "maximum": 200.0},
                    "surface_areas_m2": {"type": "object"},
                    "exempt_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
                    "pops_area_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
                    "arcade_frontage_ratio_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "slope_height_m": {"type": "number", "minimum": 0.0, "maximum": 500.0},
                    "custom_overrides": {"type": "object"},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_global_zoning_envelope,
        )
    )

    registry.register_tool(
        ToolDef(
            name="inspect_statutory_planning_conditions",
            pack_id=PACK_GLOBAL_REGULATIONS.pack_id,
            title="只读解读上位规划条件锁定台账与资料预览",
            description="严格只读查询人工锁定的上位《规划条件》台账、客体建筑敏感度覆盖表及可选的工程资料本机零外发抽取预览（绝不写入草案或修改/解锁台账）。",
            input_schema={
                "type": "object",
                "properties": {
                    "include_material_preview": {"type": "boolean"},
                    "material_ids": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "maxItems": 30,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_statutory_planning_conditions,
        )
    )

    registry.register_tool(
        ToolDef(
            name="compare_dual_track_sunlight_audit",
            pack_id=PACK_GLOBAL_REGULATIONS.pack_id,
            title="双轨场内外日照不恶化与消防登高终审对比",
            description="运行 Track-1（2.5D 扫描场内外日照不恶化+消防登高场地，联动客体敏感度覆盖与旧改锁定条件），并在存在 L5-B 三维场景时联动 Track-2 真 3D 光追进行双轨比对。",
            input_schema={
                "type": "object",
                "properties": {
                    "source": {"type": "string", "enum": ["last_massing", "workspace_buildings", "saved_study"]},
                    "study_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "selected_variant": {"type": "string", "enum": ["A", "B"]},
                    "scene_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "standard_day": {
                        "type": "string",
                        "enum": ["dahan", "dongzhi", "winter_solstice_north", "winter_solstice_south", "equinox"],
                    },
                    "climate_zone": {"type": "string", "enum": ["I", "II", "III", "IV", "V", "VI", "VII"]},
                    "required_hours": {"type": "number", "minimum": 0.5, "maximum": 8.0},
                    "step_minutes": {"type": "integer", "minimum": 5, "maximum": 60},
                    "untagged_context_policy": {
                        "type": "string",
                        "enum": ["conservative_residential", "require_verified_use"],
                    },
                    "is_old_city_renewal": {"type": "boolean"},
                    "tolerance_hours": {"type": "number", "minimum": 0.0, "maximum": 4.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_compare_dual_track_sunlight_audit,
        )
    )

    registry.register_tool(
        ToolDef(
            name="tag_context_building_sensitivity",
            pack_id=PACK_GLOBAL_REGULATIONS.pack_id,
            title="标注周边客体建筑日照敏感度（提案写入）",
            description="在 harness-proposals.duckdb 中保存周边客体建筑的日照敏感度分类（residential / special_sensitive / commercial_exempt），绝不修改现状底库或上位规划条件台账。",
            input_schema={
                "type": "object",
                "properties": {
                    "overrides": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 200,
                        "items": {
                            "type": "object",
                            "properties": {
                                "building_id": {"type": "string", "minLength": 1, "maxLength": 96},
                                "sensitivity": {
                                    "type": "string",
                                    "enum": ["residential", "special_sensitive", "commercial_exempt"],
                                },
                                "note": {"type": "string", "maxLength": 500},
                            },
                            "required": ["building_id", "sensitivity"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["overrides"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_tag_context_building_sensitivity,
        )
    )
