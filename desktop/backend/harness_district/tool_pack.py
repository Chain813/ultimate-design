"""L6-B Extension Pack (`pack_district_economics_rural`, 7 Schema-Verified Tools).

Registers cleanly into `harness_core/tool_packs` via `build_default_registry(include_extensions=True)`.
When `include_extensions=False`, L5-A base stays strictly 7 packs / 37 tools.
With all extensions loaded (L5-B + L5-C + L6-A + L6-B), catalog reaches 11 packs / 65 tools.

7 Tools (all `additionalProperties: False`):
1. `solve_district_capacity_transfer` (`read_only`, auto)
2. `preview_network_and_parcel_subdivision` (`read_only`, auto)
3. `save_network_subdivision_draft` (`proposal_write`, ask in balanced)
4. `inspect_parcel_ownership_fragmentation` (`read_only`, auto — strictly 0-byte unchanged DB!)
5. `evaluate_renewal_financial_proforma` (`read_only`, auto)
6. `evaluate_rural_consolidation_and_hazards` (`read_only`, auto)
7. `save_rural_consolidation_plan` (`proposal_write`, ask in balanced)

HARD SECURITY INVARIANT:
- ZERO tool in this pack (or anywhere in `ToolRegistry`) may lock/edit/unlock
  `planning_conditions_ledger` OR write/upsert/delete `parcel_ownership_registry`.
- `workspace.duckdb` and `project-materials.duckdb` are strictly READ-ONLY.
- All mutable Harness drafts/plans persist strictly inside `<project_dir>/harness-proposals.duckdb`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from desktop.backend.harness_core.tool_packs import (
    is_num,
    make_receipt_id,
    open_workspace_ro,
    read_layer_features_ro,
    resolve_boundary_meta_ro,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_district.capacity_transfer import (
    CAPACITY_TRANSFER_REV,
    solve_district_capacity_transfer,
)
from desktop.backend.harness_district.network_subdivision import (
    NETWORK_SUBDIVISION_REV,
    NetworkSubdivisionStore,
    apply_intersection_sight_chamfer,
    connect_dead_end_road,
    subdivide_or_merge_parcels,
    widen_road_and_deduct_parcels,
)
from desktop.backend.harness_district.renewal_proforma import (
    ParcelOwnershipStore,
    analyze_ownership_fragmentation,
    solve_renewal_proforma,
)
from desktop.backend.harness_planning import LEGAL_DISCLAIMER
from desktop.backend.harness_planning.rural_consolidation import (
    RuralConsolidationStore,
    solve_rural_consolidation,
)
from desktop.backend.harness_s5.readonly_mcp import _main_tables, _table_columns

PACK_DISTRICT_ECONOMICS_RURAL = ToolPack(
    pack_id="pack_district_economics_rural",
    title="片区容量统筹、更新算账与全域整治",
    description=(
        "支持单元总容量锁定与跨地块容积率转移（严格遵守上位锁定条件）、语义路网断头路打通/拓宽扣减/切角与面积守恒宗地分合、"
        "产权碎片化只读核验（严禁智能体改写权属台账）、城市更新全周期财务平衡测算（NPV/IRR/动态回收期/盈亏平衡容积率），"
        "以及全域高标准农田整治、空心村宅基地复垦指标、山洪地灾硬红线避让与老龄化/返乡弹性乡村设施核算。"
    ),
    default_loaded_for_modes=(),
)


# ---------------------------------------------------------------------------
# Shared Semantic Dispatch & Read-Only Workspace Fallbacks
# ---------------------------------------------------------------------------


def _road_ref_of(item: dict[str, Any], idx: int) -> str:
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    raw = (
        item.get("road_ref")
        or item.get("id")
        or props.get("road_ref")
        or props.get("id")
        or f"road_{idx + 1}"
    )
    return str(raw).strip()


def _parcel_id_of(item: dict[str, Any], idx: int) -> str:
    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
    raw = (
        item.get("parcel_id")
        or item.get("parcel_ref")
        or item.get("id")
        or props.get("parcel_id")
        or f"parcel_{idx + 1}"
    )
    return str(raw).strip()


def _resolve_road_ref(roads: list[dict[str, Any]], requested_ref: str) -> str:
    req = str(requested_ref or "").strip()
    if not req:
        raise ValueError("road_ref must be a non-empty string")
    refs = [_road_ref_of(r, idx) for idx, r in enumerate(roads)]
    if req in refs:
        return req
    candidates = [f"road_{req}"]
    if req.startswith("road_"):
        candidates.append(req[len("road_") :])
    for cand in candidates:
        if cand in refs:
            return cand
    return req


def _filter_parcels_by_refs(
    parcels: list[dict[str, Any]],
    parcel_refs: list[str] | None,
) -> list[dict[str, Any]]:
    if not parcel_refs:
        return list(parcels)
    by_id: dict[str, dict[str, Any]] = {}
    for idx, p in enumerate(parcels):
        pid = _parcel_id_of(p, idx)
        by_id[pid] = p
        if pid.startswith("plot_"):
            by_id.setdefault(pid[len("plot_") :], p)
        else:
            by_id.setdefault(f"plot_{pid}", p)

    selected: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw_ref in parcel_refs:
        key = str(raw_ref or "").strip()
        matched = by_id.get(key)
        if matched is None and key.startswith("plot_"):
            matched = by_id.get(key[len("plot_") :])
        if matched is None and not key.startswith("plot_"):
            matched = by_id.get(f"plot_{key}")
        if matched is None:
            raise ValueError(f"parcel_ref not found: {key!r}")
        obj_id = id(matched)
        if obj_id not in seen:
            seen.add(obj_id)
            selected.append(matched)
    return selected


def dispatch_network_subdivision_op(
    *,
    op: str,
    roads: list[dict[str, Any]] | None = None,
    parcels: list[dict[str, Any]] | None = None,
    target_road_ref: str | None = None,
    connect_to_road_ref: str | None = None,
    new_width_m: float = 12.0,
    existing_width_m: float | None = None,
    proposed_width_m: float | None = None,
    min_buildable_area_m2: float = 400.0,
    chamfer_m: float = 5.0,
    proximity_tolerance_m: float = 25.0,
    parcel_refs: list[str] | None = None,
    split_axis: str = "minor",
    split_ratios: list[float] | None = None,
    split_line_road_ref: str | None = None,
    internal_road_width_m: float = 0.0,
    protected_locks: list[dict[str, Any]] | None = None,
    analysis_crs: str | None = "auto",
) -> dict[str, Any]:
    """Unified semantic dispatcher for all 5 road-network & parcel subdivision operators."""
    op_clean = str(op or "").strip().lower()
    road_list = list(roads or [])
    parcel_list = list(parcels or [])

    if op_clean == "connect_dead_end":
        if not target_road_ref or not str(target_road_ref).strip():
            raise ValueError("target_road_ref is required for op='connect_dead_end'")
        resolved_target = _resolve_road_ref(road_list, target_road_ref) if road_list else str(target_road_ref).strip()
        resolved_dest = (
            _resolve_road_ref(road_list, connect_to_road_ref)
            if (connect_to_road_ref and road_list)
            else connect_to_road_ref
        )
        res = connect_dead_end_road(
            road_list,
            resolved_target,
            connect_to_road_ref=resolved_dest,
            new_width_m=new_width_m,
            protected_locks=protected_locks,
            analysis_crs=analysis_crs,
        )
        return {"op": "connect_dead_end", **res}

    if op_clean == "widen_road":
        if existing_width_m is None or proposed_width_m is None:
            raise ValueError("existing_width_m and proposed_width_m are required for op='widen_road'")
        if not road_list:
            return {
                "operator_rev": NETWORK_SUBDIVISION_REV,
                "analysis_crs": None,
                "op": "widen_road",
                "status": "insufficient_data",
                "reason_code": "NO_ROADS",
                "existing_width_m": existing_width_m,
                "proposed_width_m": proposed_width_m,
                "parcels": [],
                "overlay_geojson": {"type": "FeatureCollection", "features": []},
                "disclaimer": LEGAL_DISCLAIMER,
            }
        if target_road_ref:
            resolved_ref = _resolve_road_ref(road_list, target_road_ref)
            road_item = next(
                (r for idx, r in enumerate(road_list) if _road_ref_of(r, idx) == resolved_ref),
                None,
            )
            if road_item is None:
                raise ValueError(f"target_road_ref not found: {target_road_ref!r}")
        elif len(road_list) == 1:
            road_item = road_list[0]
        else:
            raise ValueError("target_road_ref is required for op='widen_road' when multiple roads are present")
        road_geom = road_item.get("geometry", road_item)
        selected_parcels = _filter_parcels_by_refs(parcel_list, parcel_refs)
        res = widen_road_and_deduct_parcels(
            road_geom,
            selected_parcels,
            existing_width_m=existing_width_m,
            proposed_width_m=proposed_width_m,
            min_buildable_area_m2=min_buildable_area_m2,
            analysis_crs=analysis_crs,
        )
        out_widen = {"op": "widen_road", **res}
        if "total_deducted_area_m2" in out_widen:
            out_widen.setdefault("deducted_area_m2", out_widen["total_deducted_area_m2"])
        return out_widen

    if op_clean == "sight_chamfer":
        selected_parcels = _filter_parcels_by_refs(parcel_list, parcel_refs)
        if not selected_parcels:
            return {
                "operator_rev": NETWORK_SUBDIVISION_REV,
                "analysis_crs": None,
                "op": "sight_chamfer",
                "status": "insufficient_data",
                "reason_code": "NO_PARCELS",
                "chamfer_m": chamfer_m,
                "chamfered_corner_count": 0,
                "overlay_geojson": {"type": "FeatureCollection", "features": []},
                "disclaimer": LEGAL_DISCLAIMER,
            }
        if len(selected_parcels) > 1:
            raise ValueError("sight_chamfer requires a single target parcel (specify parcel_refs with 1 parcel)")
        parcel_geom = selected_parcels[0].get("geometry", selected_parcels[0])
        res = apply_intersection_sight_chamfer(
            parcel_geom,
            road_list,
            chamfer_m=chamfer_m,
            proximity_tolerance_m=proximity_tolerance_m,
            analysis_crs=analysis_crs,
        )
        return {"op": "sight_chamfer", **res}

    if op_clean == "split_by_ratio":
        selected_parcels = _filter_parcels_by_refs(parcel_list, parcel_refs)
        resolved_split_road = (
            _resolve_road_ref(road_list, split_line_road_ref)
            if (split_line_road_ref and road_list)
            else split_line_road_ref
        )
        return subdivide_or_merge_parcels(
            selected_parcels,
            op="split_by_ratio",
            split_axis=split_axis,
            split_ratios=split_ratios,
            split_line_road_ref=resolved_split_road,
            road_geoms=road_list or None,
            internal_road_width_m=internal_road_width_m,
            analysis_crs=analysis_crs,
        )

    if op_clean == "merge":
        selected_parcels = _filter_parcels_by_refs(parcel_list, parcel_refs)
        return subdivide_or_merge_parcels(
            selected_parcels,
            op="merge",
            analysis_crs=analysis_crs,
        )

    raise ValueError(
        f"Unsupported network subdivision op: {op!r} "
        "(expected one of ['connect_dead_end', 'merge', 'sight_chamfer', 'split_by_ratio', 'widen_road'])"
    )


def _read_workspace_plots_for_capacity_ro(
    ctx: ToolContext,
    *,
    limit: int = 200,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Read workspace plots + optional `plot_massing_schemes` strictly read-only.

    Returns `(parcels, missing_parcel_ids)`. If ANY valid workspace plot lacks a finite
    non-negative `target_far`, `missing_parcel_ids` captures all such plot IDs so callers
    NEVER silently drop plots and distort unit total GFA balance.
    """
    feats, _ = read_layer_features_ro(ctx, "plots", limit=limit)
    if not feats:
        return [], []

    schemes: dict[str, dict[str, Any]] = {}
    with open_workspace_ro(ctx) as (db, _src):
        if db is not None and "plot_massing_schemes" in _main_tables(db):
            scols = _table_columns(db, "plot_massing_schemes")
            if "plot_id" in scols:
                lu_c = "landuse_code" if "landuse_code" in scols else "NULL"
                far_c = "target_far" if "target_far" in scols else "NULL"
                h_c = "height_limit_m" if "height_limit_m" in scols else ("height_m" if "height_m" in scols else "NULL")
                try:
                    for sr in db.execute(
                        f"SELECT plot_id, {lu_c}, {far_c}, {h_c} FROM plot_massing_schemes"
                    ).fetchall():
                        schemes[str(sr[0])] = {
                            "landuse_code": sr[1],
                            "far": sr[2],
                            "max_height_m": sr[3],
                        }
                except Exception:
                    pass

    out: list[dict[str, Any]] = []
    missing_parcel_ids: list[str] = []
    for idx, f in enumerate(feats):
        geom = f.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        fid = str(f.get("id") or "").strip()
        parcel_id = f"plot_{fid}" if fid and not fid.startswith("plot_") else (fid or f"plot_{idx + 1}")
        props = f.get("properties") or {}
        sch = schemes.get(fid) or {}
        raw_far = sch.get("far")
        if not is_num(raw_far):
            raw_far = props.get("target_far") if is_num(props.get("target_far")) else props.get("far")
        if not is_num(raw_far) or float(raw_far) < 0.0:
            missing_parcel_ids.append(parcel_id)
            continue
        far_val = float(raw_far)
        rec: dict[str, Any] = {
            "parcel_id": parcel_id,
            "geometry": geom,
            "landuse_code": str(sch.get("landuse_code") or props.get("landuse_code") or ""),
            "base_far": far_val,
            "max_far": far_val,
            "role": "fixed",
        }
        if is_num(sch.get("max_height_m")) and float(sch["max_height_m"]) > 0.0:
            rec["max_height_m"] = float(sch["max_height_m"])
        out.append(rec)

    return out, missing_parcel_ids


def _read_workspace_roads_named_ro(ctx: ToolContext, *, limit: int = 300) -> list[dict[str, Any]]:
    feats, _ = read_layer_features_ro(ctx, "roads", limit=limit)
    out: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") not in ("LineString", "MultiLineString"):
            continue
        fid = str(f.get("id") or "").strip()
        ref = f"road_{fid}" if fid and not fid.startswith("road_") else (fid or f"road_{len(out) + 1}")
        out.append({"road_ref": ref, "geometry": geom})
    return out


def _read_workspace_parcels_named_ro(ctx: ToolContext, *, limit: int = 200) -> list[dict[str, Any]]:
    feats, _ = read_layer_features_ro(ctx, "plots", limit=limit)
    out: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        fid = str(f.get("id") or "").strip()
        pid = f"plot_{fid}" if fid and not fid.startswith("plot_") else (fid or f"plot_{len(out) + 1}")
        out.append({"parcel_id": pid, "geometry": geom})
    return out


# ---------------------------------------------------------------------------
# Tool Handlers (5 read_only + 2 proposal_write; ZERO ledger/ownership writes)
# ---------------------------------------------------------------------------


def _handle_solve_district_capacity_transfer(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    transfer_policy = str(args.get("transfer_policy") or "tod_priority")
    parcels = list(args.get("parcels") or [])
    if not parcels:
        ws_parcels, missing_parcel_ids = _read_workspace_plots_for_capacity_ro(ctx)
        if missing_parcel_ids:
            missing_inputs = [
                "parcels.base_far",
                *[f"parcels[{mpid}].base_far" for mpid in missing_parcel_ids],
            ]
            return {
                "operator_rev": CAPACITY_TRANSFER_REV,
                "analysis_crs": None,
                "status": "insufficient_data",
                "reason_code": "MISSING_PARCEL_BASE_FAR",
                "transfer_policy": transfer_policy,
                "unit_total_gfa_cap_m2": round(float(args["unit_total_gfa_cap_m2"]), 2),
                "before_unit_gfa_m2": None,
                "after_unit_gfa_m2": None,
                "sending_deficit_gfa_m2": None,
                "total_receiving_headroom_gfa_m2": None,
                "total_transferred_gfa_m2": None,
                "unabsorbed_gfa_m2": None,
                "unit_balance_ok": None,
                "traffic_capacity_status": "insufficient_data",
                "traffic_analysis": None,
                "facility_capacity": {
                    "status": "insufficient_data",
                    "reason_code": "MISSING_PARCEL_BASE_FAR",
                    "missing_inputs": missing_inputs,
                    "estimated_population": None,
                    "residential_gfa_m2": None,
                    "requirements_m2": None,
                    "supplied_m2": args.get("supplied_facilities_m2"),
                    "deficits_m2": None,
                },
                "locked_conditions_meta": None,
                "parcels": [],
                "transfer_flows": [],
                "overlay_geojson": {"type": "FeatureCollection", "features": []},
                "missing_inputs": missing_inputs,
                "missing_parcel_ids": missing_parcel_ids,
                "message": (
                    f"工作空间地块（{', '.join(missing_parcel_ids[:10])}）尚未配置有效基准容积率"
                    "（plot_massing_schemes.target_far），为避免单元总建面失真，请显式传入完整地块基准容积率参数。"
                ),
                "disclaimer": LEGAL_DISCLAIMER,
                "receipt_id": make_receipt_id("cap_xfer"),
            }
        parcels = ws_parcels

    res = solve_district_capacity_transfer(
        parcels,
        float(args["unit_total_gfa_cap_m2"]),
        population_per_100m2_res=args.get("population_per_100m2_res"),
        district_road_capacity_pcu_hr=args.get("district_road_capacity_pcu_hr"),
        supplied_facilities_m2=args.get("supplied_facilities_m2"),
        transfer_policy=transfer_policy,
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
        auto_mode_share=float(args.get("auto_mode_share", 0.30)),
        avg_occupancy=float(args.get("avg_occupancy", 1.30)),
        analysis_crs=args.get("analysis_crs") or "auto",
    )
    return {**res, "receipt_id": make_receipt_id("cap_xfer")}


def _run_network_subdivision_from_args(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    roads = list(args["roads"]) if args.get("roads") else _read_workspace_roads_named_ro(ctx)
    parcels = list(args["parcels"]) if args.get("parcels") else _read_workspace_parcels_named_ro(ctx)
    return dispatch_network_subdivision_op(
        op=str(args["op"]),
        roads=roads,
        parcels=parcels,
        target_road_ref=args.get("target_road_ref"),
        connect_to_road_ref=args.get("connect_to_road_ref"),
        new_width_m=float(args.get("new_width_m", 12.0)),
        existing_width_m=args.get("existing_width_m"),
        proposed_width_m=args.get("proposed_width_m"),
        min_buildable_area_m2=float(args.get("min_buildable_area_m2", 400.0)),
        chamfer_m=float(args.get("chamfer_m", 5.0)),
        proximity_tolerance_m=float(args.get("proximity_tolerance_m", 25.0)),
        parcel_refs=args.get("parcel_refs"),
        split_axis=str(args.get("split_axis") or "minor"),
        split_ratios=args.get("split_ratios"),
        split_line_road_ref=args.get("split_line_road_ref"),
        internal_road_width_m=float(args.get("internal_road_width_m", 0.0)),
        protected_locks=args.get("protected_locks"),
        analysis_crs=args.get("analysis_crs") or "auto",
    )


def _handle_preview_network_and_parcel_subdivision(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_network_subdivision_from_args(ctx, args)
    return {**res, "receipt_id": make_receipt_id("net_prev")}


def _handle_save_network_subdivision_draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_network_subdivision_from_args(ctx, args)
    op_kind = str(args["op"]).strip().lower()
    title = str(args.get("title") or f"路网宗地重构_{op_kind}").strip()[:120]
    saved = NetworkSubdivisionStore(ctx.project_dir, ctx.project_id).save_draft(
        op_kind=op_kind,
        title=title,
        request_payload=dict(args),
        result=res,
        draft_id=args.get("draft_id"),
    )
    return {
        **res,
        "draft_id": saved["draft_id"],
        "op_kind": saved["op_kind"],
        "title": saved["title"],
        "created_at": saved["created_at"],
        "receipt_id": saved["draft_id"],
    }


def _handle_inspect_parcel_ownership_fragmentation(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """STRICTLY READ-ONLY: zero DDL, zero writes to `parcel_ownership_registry` or `harness-proposals.duckdb`."""
    records: list[dict[str, Any]] = []
    if ctx.project_dir and Path(ctx.project_dir).exists():
        records = ParcelOwnershipStore(ctx.project_dir, ctx.project_id).list_records()
    frag = analyze_ownership_fragmentation(
        records,
        renewal_mode=str(args.get("renewal_mode") or "organic_mixed"),
        consent_threshold_pct=args.get("consent_threshold_pct"),
    )
    return {
        "status": frag["status"],
        "reason_code": frag["reason_code"],
        "project_id": ctx.project_id,
        "read_only_enforced": True,
        "human_registry_required_note": (
            "地块产权与搬迁意愿台账仅允许规划师经人工核验后在界面录入；"
            "后端智能体严格只读分析碎片化指数与持留风险，禁止改写台账。"
        ),
        "record_count": len(records),
        "records": records,
        "fragmentation": frag,
        "receipt_id": make_receipt_id("own_inspect"),
    }


def _handle_evaluate_renewal_financial_proforma(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = solve_renewal_proforma(
        site_area_m2=args.get("site_area_m2"),
        demolish_gfa_m2=args.get("demolish_gfa_m2"),
        retain_renovate_gfa_m2=args.get("retain_renovate_gfa_m2"),
        new_build_gfa_m2=args.get("new_build_gfa_m2"),
        relocation_cost_per_m2=args.get("relocation_cost_per_m2"),
        renovation_cost_per_m2=args.get("renovation_cost_per_m2"),
        new_build_cost_per_m2=args.get("new_build_cost_per_m2"),
        sale_price_per_m2=args.get("sale_price_per_m2"),
        annual_rent_per_m2=args.get("annual_rent_per_m2"),
        discount_rate_pct=args.get("discount_rate_pct"),
        horizon_years=args.get("horizon_years"),
        resettlement_return_gfa_m2=float(args.get("resettlement_return_gfa_m2", 0.0)),
        public_handover_gfa_m2=float(args.get("public_handover_gfa_m2", 0.0)),
        self_held_operating_gfa_m2=float(args.get("self_held_operating_gfa_m2", 0.0)),
        underground_gfa_m2=float(args.get("underground_gfa_m2", 0.0)),
        underground_cost_per_m2=args.get("underground_cost_per_m2"),
        transition_rent_per_m2_yr=float(args.get("transition_rent_per_m2_yr", 0.0)),
        transition_years=float(args.get("transition_years", 0.0)),
        infra_share_cny=float(args.get("infra_share_cny", 0.0)),
        land_premium_cny=float(args.get("land_premium_cny", 0.0)),
        debt_ratio_pct=float(args.get("debt_ratio_pct", 0.0)),
        debt_interest_rate_pct=float(args.get("debt_interest_rate_pct", 0.0)),
        occupancy_curve=args.get("occupancy_curve"),
        opex_ratio_pct=float(args.get("opex_ratio_pct", 0.0)),
        cap_rate_pct=args.get("cap_rate_pct"),
        government_subsidy_cny=float(args.get("government_subsidy_cny", 0.0)),
        min_target_irr_pct=args.get("min_target_irr_pct"),
        phasing_weights=args.get("phasing_weights"),
        absorption_weights=args.get("absorption_weights"),
        locked_max_far=args.get("locked_max_far"),
        project_dir=ctx.project_dir,
        project_id=ctx.project_id,
    )
    res.setdefault("operator_rev", "l6b-renewal-proforma.v1")
    res.setdefault("disclaimer", LEGAL_DISCLAIMER)
    res["locked_conditions_meta"] = res.get("planning_conditions_meta")
    return {**res, "receipt_id": make_receipt_id("proforma")}


def _run_rural_consolidation_from_args(args: dict[str, Any]) -> dict[str, Any]:
    return solve_rural_consolidation(
        village_name=str(args.get("village_name") or "未命名村庄"),
        existing_farmland_patches=args.get("existing_farmland_patches"),
        consolidated_farmland_patches=args.get("consolidated_farmland_patches"),
        agri_roads_or_canals=args.get("agri_roads_or_canals"),
        occupied_farmland_records=args.get("occupied_farmland_records"),
        supplemented_farmland_records=args.get("supplemented_farmland_records"),
        tractor_access_radius_m=float(args.get("tractor_access_radius_m", 250.0)),
        idle_homesteads=args.get("idle_homesteads"),
        reclamation_yield_ratio=float(args.get("reclamation_yield_ratio", 0.80)),
        point_supply_allocations=args.get("point_supply_allocations"),
        village_self_retained_quota_m2=float(args.get("village_self_retained_quota_m2", 0.0)),
        proposed_sites=args.get("proposed_sites"),
        flood_inundation_zones=args.get("flood_inundation_zones"),
        geohazard_zones=args.get("geohazard_zones"),
        geohazard_buffer_m=float(args.get("geohazard_buffer_m", 30.0)),
        steep_slope_gt25_zones=args.get("steep_slope_gt25_zones"),
        permanent_population=args.get("permanent_population"),
        elderly_65_plus_pct=args.get("elderly_65_plus_pct"),
        holiday_peak_population=args.get("holiday_peak_population"),
        distance_to_township_km=args.get("distance_to_township_km"),
        provided_facilities=args.get("provided_facilities"),
        water_l_per_capita_day=float(args.get("water_l_per_capita_day", 120.0)),
        sewage_discharge_coeff=float(args.get("sewage_discharge_coeff", 0.80)),
        parking_spaces_per_100_peak_pop=float(args.get("parking_spaces_per_100_peak_pop", 5.0)),
        analysis_crs=args.get("analysis_crs"),
    )


def _handle_evaluate_rural_consolidation_and_hazards(_ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_rural_consolidation_from_args(args)
    return {**res, "receipt_id": make_receipt_id("rural_cons")}


def _handle_save_rural_consolidation_plan(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    res = _run_rural_consolidation_from_args(args)
    boundary_revision, project_version = resolve_boundary_meta_ro(ctx)
    saved = RuralConsolidationStore(ctx.project_dir, ctx.project_id).save_plan(
        request_payload=dict(args),
        result=res,
        plan_id=args.get("plan_id"),
        boundary_revision=boundary_revision,
        project_version=project_version,
        note=args.get("note"),
    )
    return {
        **res,
        "plan_id": saved["plan_id"],
        "result_digest": saved["result_digest"],
        "created_at": saved["created_at"],
        "receipt_id": saved["plan_id"],
    }


# ---------------------------------------------------------------------------
# Strict JSON Schemas (`additionalProperties: False`) & Registration
# ---------------------------------------------------------------------------

_NETWORK_SUBDIVISION_PROPERTIES: dict[str, Any] = {
    "op": {
        "type": "string",
        "enum": ["connect_dead_end", "widen_road", "sight_chamfer", "split_by_ratio", "merge"],
    },
    "target_road_ref": {"type": "string", "minLength": 1, "maxLength": 128},
    "connect_to_road_ref": {"type": "string", "minLength": 1, "maxLength": 128},
    "new_width_m": {"type": "number", "minimum": 1.0, "maximum": 120.0},
    "existing_width_m": {"type": "number", "minimum": 0.5, "maximum": 200.0},
    "proposed_width_m": {"type": "number", "minimum": 0.5, "maximum": 300.0},
    "min_buildable_area_m2": {"type": "number", "minimum": 0.0, "maximum": 10000000.0},
    "chamfer_m": {"type": "number", "minimum": 0.5, "maximum": 50.0},
    "proximity_tolerance_m": {"type": "number", "minimum": 1.0, "maximum": 200.0},
    "parcel_refs": {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 128},
        "maxItems": 200,
    },
    "split_axis": {
        "type": "string",
        "enum": ["major", "along_major_axis", "minor", "along_minor_axis", "by_road_ref"],
    },
    "split_ratios": {
        "type": "array",
        "items": {"type": "number", "minimum": 0.001, "maximum": 1000.0},
        "minItems": 2,
        "maxItems": 50,
    },
    "split_line_road_ref": {"type": "string", "minLength": 1, "maxLength": 128},
    "internal_road_width_m": {"type": "number", "minimum": 0.0, "maximum": 100.0},
    "roads": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "parcels": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "protected_locks": {"type": "array", "items": {"type": "object"}, "maxItems": 200},
    "analysis_crs": {"type": "string", "minLength": 2, "maxLength": 32},
}

_RURAL_CONSOLIDATION_PROPERTIES: dict[str, Any] = {
    "village_name": {"type": "string", "minLength": 1, "maxLength": 120},
    "existing_farmland_patches": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "consolidated_farmland_patches": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "agri_roads_or_canals": {"type": ["array", "object"]},
    "occupied_farmland_records": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "supplemented_farmland_records": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "tractor_access_radius_m": {"type": "number", "minimum": 1.0, "maximum": 5000.0},
    "idle_homesteads": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "reclamation_yield_ratio": {"type": "number", "minimum": 0.60, "maximum": 0.95},
    "village_self_retained_quota_m2": {"type": "number", "minimum": 0.0, "maximum": 100000000.0},
    "point_supply_allocations": {"type": "array", "items": {"type": "object"}, "maxItems": 200},
    "proposed_sites": {"type": "array", "items": {"type": "object"}, "maxItems": 500},
    "flood_inundation_zones": {"type": ["array", "object"]},
    "geohazard_zones": {"type": ["array", "object"]},
    "geohazard_buffer_m": {"type": "number", "minimum": 0.0, "maximum": 1000.0},
    "steep_slope_gt25_zones": {"type": ["array", "object"]},
    "permanent_population": {"type": ["number", "null"], "minimum": 1.0, "maximum": 1000000.0},
    "elderly_65_plus_pct": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
    "holiday_peak_population": {"type": ["number", "null"], "minimum": 0.0, "maximum": 5000000.0},
    "distance_to_township_km": {"type": ["number", "null"], "minimum": 0.0, "maximum": 500.0},
    "provided_facilities": {"type": "object"},
    "water_l_per_capita_day": {"type": "number", "minimum": 1.0, "maximum": 1000.0},
    "sewage_discharge_coeff": {"type": "number", "minimum": 0.01, "maximum": 1.0},
    "parking_spaces_per_100_peak_pop": {"type": "number", "minimum": 0.0, "maximum": 100.0},
    "analysis_crs": {"type": "string", "minLength": 2, "maxLength": 32},
}


def register(registry: ToolRegistry) -> None:
    """Register `pack_district_economics_rural` with EXACTLY 7 schema-verified tools."""
    registry.register_pack(PACK_DISTRICT_ECONOMICS_RURAL)

    registry.register_tool(
        ToolDef(
            name="solve_district_capacity_transfer",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="片区单元总容量统筹与跨地块容积率转移",
            description=(
                "在严格遵守 L6-A 人工锁定上位容积率/限高条件下，求解片区单元总建面平衡与转出→受让地块容积率转移分配，"
                "联动路网高峰交通承载力及 GB 50180 公服承载力校核（缺失人口密度时诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "unit_total_gfa_cap_m2": {"type": "number", "minimum": 1.0, "maximum": 1000000000.0},
                    "parcels": {"type": "array", "items": {"type": "object"}, "maxItems": 300},
                    "population_per_100m2_res": {"type": ["number", "null"], "minimum": 0.01, "maximum": 50.0},
                    "district_road_capacity_pcu_hr": {"type": ["number", "null"], "minimum": 1.0, "maximum": 1000000.0},
                    "supplied_facilities_m2": {"type": "object"},
                    "transfer_policy": {
                        "type": "string",
                        "enum": ["tod_priority", "proportional_headroom", "min_height_impact"],
                    },
                    "auto_mode_share": {"type": "number", "minimum": 0.05, "maximum": 0.95},
                    "avg_occupancy": {"type": "number", "minimum": 1.0, "maximum": 4.0},
                    "analysis_crs": {"type": "string", "minLength": 2, "maxLength": 32},
                },
                "required": ["unit_total_gfa_cap_m2"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_solve_district_capacity_transfer,
        )
    )

    registry.register_tool(
        ToolDef(
            name="preview_network_and_parcel_subdivision",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="语义路网拓扑连通与面积守恒宗地分合预览",
            description=(
                "在等比米制投影平面上只读预览 5 类语义几何重构算子："
                "断头路打通（connect_dead_end）、道路拓宽红线扣减（widen_road）、路口切角（sight_chamfer）、"
                "面积守恒地块按比切分（split_by_ratio）与相邻宗地合宗（merge），绝不写入底库。"
            ),
            input_schema={
                "type": "object",
                "properties": dict(_NETWORK_SUBDIVISION_PROPERTIES),
                "required": ["op"],
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_preview_network_and_parcel_subdivision,
        )
    )

    registry.register_tool(
        ToolDef(
            name="save_network_subdivision_draft",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="保存经核验的路网与宗地重构草案（提案写入）",
            description=(
                "服务端重新确定性求解并核验路网/宗地重构结果后，将草案持久化写入 harness-proposals.duckdb "
                "的 network_subdivision_drafts 表（平衡模式下须经人工确认）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    **_NETWORK_SUBDIVISION_PROPERTIES,
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "draft_id": {"type": "string", "minLength": 1, "maxLength": 64},
                },
                "required": ["op"],
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_save_network_subdivision_draft,
        )
    )

    registry.register_tool(
        ToolDef(
            name="inspect_parcel_ownership_fragmentation",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="只读分析地块产权碎片化与搬迁持留风险",
            description=(
                "严格只读查询人工核验录入的 parcel_ownership_registry 产权台账，计算香农熵、碎片化指数、"
                "加权签约意愿率与持留风险等级（未录入时诚实返回 insufficient_data，严禁改写台账）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "renewal_mode": {
                        "type": "string",
                        "enum": ["organic_mixed", "micro_renewal", "partial_demolition", "full_demolition"],
                    },
                    "consent_threshold_pct": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_inspect_parcel_ownership_fragmentation,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_renewal_financial_proforma",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="城市更新全周期财务平衡 Pro Forma 测算",
            description=(
                "核算拆迁/改造/新建/地下及融资利息全周期投资、销售与自持 NOI 现金流，输出 NPV、IRR、动态回收期、"
                "峰值资金缺口与盈亏平衡容积率，并校核是否超出 L6-A 人工锁定容积率上限（缺失关键单价诚实返回 insufficient_data）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "site_area_m2": {"type": ["number", "null"], "minimum": 0.01, "maximum": 1000000000.0},
                    "demolish_gfa_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000000.0},
                    "retain_renovate_gfa_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000000.0},
                    "new_build_gfa_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000000.0},
                    "resettlement_return_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 1000000000.0},
                    "public_handover_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 1000000000.0},
                    "self_held_operating_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 1000000000.0},
                    "underground_gfa_m2": {"type": "number", "minimum": 0.0, "maximum": 1000000000.0},
                    "relocation_cost_per_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000.0},
                    "renovation_cost_per_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000.0},
                    "new_build_cost_per_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000.0},
                    "underground_cost_per_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1000000.0},
                    "sale_price_per_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 2000000.0},
                    "annual_rent_per_m2": {"type": ["number", "null"], "minimum": 0.0, "maximum": 500000.0},
                    "discount_rate_pct": {"type": ["number", "null"], "minimum": 0.0, "maximum": 100.0},
                    "horizon_years": {"type": ["integer", "null"], "minimum": 1, "maximum": 50},
                    "transition_rent_per_m2_yr": {"type": "number", "minimum": 0.0, "maximum": 100000.0},
                    "transition_years": {"type": "number", "minimum": 0.0, "maximum": 20.0},
                    "infra_share_cny": {"type": "number", "minimum": 0.0, "maximum": 1e14},
                    "land_premium_cny": {"type": "number", "minimum": 0.0, "maximum": 1e14},
                    "debt_ratio_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "debt_interest_rate_pct": {"type": "number", "minimum": 0.0, "maximum": 50.0},
                    "occupancy_curve": {
                        "type": "array",
                        "items": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                        "minItems": 1,
                        "maxItems": 55,
                    },
                    "opex_ratio_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "cap_rate_pct": {"type": ["number", "null"], "minimum": 0.01, "maximum": 100.0},
                    "government_subsidy_cny": {"type": "number", "minimum": 0.0, "maximum": 1e14},
                    "min_target_irr_pct": {"type": ["number", "null"], "minimum": -50.0, "maximum": 200.0},
                    "phasing_weights": {
                        "type": "array",
                        "items": {"type": "number", "minimum": 0.0},
                        "minItems": 1,
                        "maxItems": 55,
                    },
                    "absorption_weights": {
                        "type": "array",
                        "items": {"type": "number", "minimum": 0.0},
                        "minItems": 1,
                        "maxItems": 55,
                    },
                    "locked_max_far": {"type": ["number", "null"], "minimum": 0.01, "maximum": 30.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_renewal_financial_proforma,
        )
    )

    registry.register_tool(
        ToolDef(
            name="evaluate_rural_consolidation_and_hazards",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="全域土地综合整治、灾害红线避让与弹性乡村设施核算",
            description=(
                "综合核算高标准农田连片度与等别占补平衡、空心村宅基地复垦与点状供地指标、"
                "山洪/地灾缓冲/>25°陡坡硬红线避让（缺失灾区图层诚实返回 insufficient_data），"
                "以及老龄化与节假日返乡峰值弹性公服市政承载力。"
            ),
            input_schema={
                "type": "object",
                "properties": dict(_RURAL_CONSOLIDATION_PROPERTIES),
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            handler=_handle_evaluate_rural_consolidation_and_hazards,
        )
    )

    registry.register_tool(
        ToolDef(
            name="save_rural_consolidation_plan",
            pack_id=PACK_DISTRICT_ECONOMICS_RURAL.pack_id,
            title="保存经核验的全域土地综合整治方案（提案写入）",
            description=(
                "服务端重新运行全域农田整治、宅基地复垦、灾害红线避让与弹性设施核算后，"
                "将方案持久化写入 harness-proposals.duckdb 的 rural_consolidation_plans 表（平衡模式下须经人工确认）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    **_RURAL_CONSOLIDATION_PROPERTIES,
                    "plan_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "note": {"type": "string", "maxLength": 500},
                },
                "additionalProperties": False,
            },
            risk_level="proposal_write",
            requires_approval_in_balanced=True,
            handler=_handle_save_rural_consolidation_plan,
        )
    )
