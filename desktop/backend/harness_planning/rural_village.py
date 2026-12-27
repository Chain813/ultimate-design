"""Rural & Village Planning Solver ('多规合一' 实用性村庄规划) + Isolated DuckDB Persistence.

Implements China's statutory village classification and territorial rural controls:
1. Four official village categories (`VILLAGE_CATEGORIES`):
   - `jiju_tisheng` (集聚提升类): controlled renewal & homestead supply inside construction boundary.
   - `chengjiao_ronghe` (城郊融合类): urban-rural integration, higher collective commercial allowance.
   - `tese_baohu` (特色保护类): strict height <= 10.0m & heritage preservation lock.
   - `banqian_chebing` (搬迁撤并类): hard blocks new permanent homestead or collective commercial expansion.
2. Village construction boundary (`村庄建设边界`) containment check in metric CRS.
3. Homestead (`宅基地`) per-household footprint cap (80-240 m², default 160 m²), floor cap (<= 3),
   height cap (<= 12m, or <= 10m for `tese_baohu`), and `一户一宅` duplicate household check.
4. Farmland requisition-compensation balance (`耕地占补平衡`: `supplemented >= occupied`,
   and `occupied_permanent_farmland_m2 == 0` hard redline).
5. Collective commercial construction land (`集体经营性建设用地`) ratio & 6-item rural
   public service / sewage / waste facility checklist.
6. Persistence strictly inside `<project_dir>/harness-proposals.duckdb` (`rural_village_plans`
   table using `_DB_LOCK` & `_DB_CONFIG`, plus optional `ProposalTreeStore` node). NEVER touches
   `workspace.duckdb`.
"""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
from shapely.ops import unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    _now_iso,
    _num,
    _opt_float,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_r0.contracts import digest
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from desktop.backend.harness_sp1.store import (
    ALLOWED_SKILLS,
    ProposalTreeStore,
    _DB_CONFIG,
    _DB_LOCK,
    _check_ref,
    _db_path,
    _encode,
    _init_tables,
    _table_exists_ro,
    parse_store_limit,
)

RURAL_VILLAGE_REV = "l4-rural-village.v1"
BOUNDARY_TOLERANCE_M2 = 0.1

VILLAGE_CATEGORIES: dict[str, dict[str, Any]] = {
    "jiju_tisheng": {
        "label": "集聚提升类",
        "allow_new_homestead": True,
        "default_max_height_m": 12.0,
        "default_max_floors": 3,
        "default_collective_commercial_max_pct": 15.0,
        "require_heritage_lock": False,
        "policy_note": "允许在村庄建设边界内有序推进宅基地整理更新与配套提升，严守一户一宅与耕地占补平衡。",
    },
    "chengjiao_ronghe": {
        "label": "城郊融合类",
        "allow_new_homestead": True,
        "default_max_height_m": 12.0,
        "default_max_floors": 3,
        "default_collective_commercial_max_pct": 25.0,
        "require_heritage_lock": False,
        "policy_note": "衔接城镇基础设施与公共服务共享，适度统筹集体经营性建设用地，严守开发边界与农田红线。",
    },
    "tese_baohu": {
        "label": "特色保护类",
        "allow_new_homestead": True,
        "default_max_height_m": 10.0,
        "default_max_floors": 3,
        "default_collective_commercial_max_pct": 15.0,
        "require_heritage_lock": True,
        "policy_note": "严格保护历史风貌与传统民居格局，建筑限高≤10.0m，禁止违规拆改历史传统建筑。",
    },
    "banqian_chebing": {
        "label": "搬迁撤并类",
        "allow_new_homestead": False,
        "default_max_height_m": 10.0,
        "default_max_floors": 2,
        "default_collective_commercial_max_pct": 0.0,
        "require_heritage_lock": False,
        "policy_note": "禁止新增永久性宅基地及经营性建设用地扩张，仅允许保障安全底线的危房临时排险与复垦腾退。",
    },
}

RURAL_FACILITY_ITEMS: dict[str, str] = {
    "village_clinic": "村卫生室/基层医疗点",
    "elderly_daycare": "农村幸福院/日间照料中心",
    "cultural_square": "党群服务中心/文化活动广场",
    "sewage_treatment": "生活污水处理设施与管网",
    "waste_sorting_station": "生活垃圾分类收集转运点",
    "drinking_water_safe": "农村安全饮水工程保障",
}


def _init_rural_tables(db: duckdb.DuckDBPyConnection) -> None:
    _init_tables(db)
    db.execute("""
        CREATE TABLE IF NOT EXISTS rural_village_plans (
            project_id VARCHAR NOT NULL,
            plan_id VARCHAR NOT NULL,
            village_name VARCHAR NOT NULL,
            village_category VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            reason_code VARCHAR NOT NULL,
            analysis_crs VARCHAR,
            boundary_revision VARCHAR,
            project_version BIGINT,
            request_json VARCHAR NOT NULL,
            result_json VARCHAR NOT NULL,
            tree_node_id VARCHAR,
            created_at VARCHAR NOT NULL,
            PRIMARY KEY (project_id, plan_id)
        )
    """)


def solve_rural_village_plan(
    *,
    village_name: str,
    village_category: str,
    village_boundary: dict[str, Any] | None = None,
    homesteads: list[dict[str, Any]] | None = None,
    homestead_cap_m2: float = 160.0,
    max_floors: int = 3,
    max_height_m: float | None = None,
    occupied_farmland_m2: float | None = None,
    supplemented_farmland_m2: float | None = None,
    occupied_permanent_farmland_m2: float = 0.0,
    collective_commercial_parcels: list[dict[str, Any]] | None = None,
    collective_commercial_area_m2: float | None = None,
    collective_commercial_max_ratio_pct: float | None = None,
    heritage_preserved: bool | None = None,
    heritage_demolition_count: int = 0,
    facilities_checklist: dict[str, bool] | None = None,
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Run deterministic statutory compliance checks for a '多规合一' Practical Village Plan."""
    cat_key = str(village_category or "").strip().lower()
    if cat_key not in VILLAGE_CATEGORIES:
        raise ValueError(
            f"Unsupported village_category: {village_category!r} "
            f"(expected one of {sorted(VILLAGE_CATEGORIES)})"
        )
    policy = VILLAGE_CATEGORIES[cat_key]
    vname = str(village_name or "").strip()[:120] or "未命名村庄"

    cap_m2 = float(homestead_cap_m2)
    if not _num(cap_m2) or not (80.0 <= cap_m2 <= 240.0):
        raise ValueError("homestead_cap_m2 须在 [80.0, 240.0] m² 范围内。")
    eff_max_floors = int(max_floors)
    if not (1 <= eff_max_floors <= 6):
        raise ValueError("max_floors 须在 [1, 6] 范围内。")

    cat_h_cap = float(policy["default_max_height_m"])
    if max_height_m is not None and _num(max_height_m):
        eff_max_height_m = min(float(max_height_m), cat_h_cap) if cat_key == "tese_baohu" else float(max_height_m)
    else:
        eff_max_height_m = cat_h_cap

    max_cc_ratio = (
        float(collective_commercial_max_ratio_pct)
        if _num(collective_commercial_max_ratio_pct)
        else float(policy["default_collective_commercial_max_pct"])
    )

    # Parse all geometries to determine if metric CRS plane is needed
    vb_wgs = None
    if village_boundary is not None:
        vb_list = extract_geometries(village_boundary, allowed_kinds=("Polygon", "MultiPolygon"))
        if vb_list:
            vb_wgs = unary_union(vb_list)

    parsed_homesteads: list[dict[str, Any]] = []
    for idx, h in enumerate(homesteads or []):
        if not isinstance(h, dict):
            continue
        geom_wgs = None
        if h.get("geometry") is not None:
            try:
                glist = extract_geometries(h["geometry"], allowed_kinds=("Polygon", "MultiPolygon"))
                if glist:
                    geom_wgs = glist[0]
            except _GEOM_ERRORS:
                pass
        parsed_homesteads.append({
            "homestead_id": str(h.get("homestead_id") or h.get("id") or f"hs_{idx + 1}").strip(),
            "household_id": str(h.get("household_id") or "").strip() or None,
            "footprint_in": _opt_float(h.get("footprint_m2")),
            "floors": int(round(float(h["floors"]))) if _num(h.get("floors")) else None,
            "height_m": _opt_float(h.get("height_m")),
            "is_new": bool(h.get("is_new", False)),
            "is_heritage": bool(h.get("is_heritage", False)),
            "wgs_geom": geom_wgs,
        })

    parsed_cc: list[dict[str, Any]] = []
    for idx, cp in enumerate(collective_commercial_parcels or []):
        if not isinstance(cp, dict):
            continue
        geom_wgs = None
        if cp.get("geometry") is not None:
            try:
                glist = extract_geometries(cp["geometry"], allowed_kinds=("Polygon", "MultiPolygon"))
                if glist:
                    geom_wgs = glist[0]
            except _GEOM_ERRORS:
                pass
        parsed_cc.append({
            "parcel_id": str(cp.get("parcel_id") or cp.get("id") or f"cc_{idx + 1}").strip(),
            "area_in": _opt_float(cp.get("area_m2")),
            "wgs_geom": geom_wgs,
        })

    geom_pool = []
    if vb_wgs is not None:
        geom_pool.append(vb_wgs)
    geom_pool.extend(h["wgs_geom"] for h in parsed_homesteads if h["wgs_geom"] is not None)
    geom_pool.extend(c["wgs_geom"] for c in parsed_cc if c["wgs_geom"] is not None)

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=analysis_crs) if geom_pool else None
    crs_str = plane.dst.to_string() if plane is not None else None

    vb_proj = plane.project(vb_wgs) if (plane is not None and vb_wgs is not None) else None
    for h in parsed_homesteads:
        if plane is not None and h["wgs_geom"] is not None:
            h["proj_geom"] = plane.project(h["wgs_geom"])
            h["footprint_m2"] = round(float(h["proj_geom"].area), 2)
        else:
            h["proj_geom"] = None
            h["footprint_m2"] = round(float(h["footprint_in"]), 2) if h["footprint_in"] is not None else None

    for c in parsed_cc:
        if plane is not None and c["wgs_geom"] is not None:
            c["proj_geom"] = plane.project(c["wgs_geom"])
            c["area_m2"] = round(float(c["proj_geom"].area), 2)
        else:
            c["proj_geom"] = None
            c["area_m2"] = round(float(c["area_in"]), 2) if c["area_in"] is not None else 0.0

    all_violations: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []

    if plane is not None and vb_proj is not None:
        gj = safe_geojson_output(plane, vb_proj)
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "village_construction_boundary",
                    "village_name": vname,
                    "village_category": cat_key,
                    "area_m2": round(float(vb_proj.area), 2),
                },
            })

    # ------------------------------------------------------------------
    # 1. Village Construction Boundary Containment Check (村庄建设边界)
    # ------------------------------------------------------------------
    boundary_violations: list[dict[str, Any]] = []
    outside_geoms: list[Any] = []
    geom_checked_count = 0

    if vb_proj is None:
        boundary_check: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_VILLAGE_BOUNDARY",
            "village_boundary_area_m2": None,
            "checked_parcel_count": 0,
            "outside_area_m2": None,
            "outside_geojson": None,
            "violations": [],
        }
    else:
        for h in parsed_homesteads:
            if h["proj_geom"] is None:
                continue
            geom_checked_count += 1
            diff = h["proj_geom"].difference(vb_proj)
            if diff.area > BOUNDARY_TOLERANCE_M2:
                outside_geoms.append(diff)
                v = {
                    "code": "OUTSIDE_VILLAGE_CONSTRUCTION_BOUNDARY",
                    "target_id": h["homestead_id"],
                    "target_kind": "homestead",
                    "outside_area_m2": round(float(diff.area), 2),
                    "message": f"宅基地 {h['homestead_id']} 超出村庄建设边界 {diff.area:.2f} m²。",
                }
                boundary_violations.append(v)
                all_violations.append(v)
        for c in parsed_cc:
            if c["proj_geom"] is None:
                continue
            geom_checked_count += 1
            diff = c["proj_geom"].difference(vb_proj)
            if diff.area > BOUNDARY_TOLERANCE_M2:
                outside_geoms.append(diff)
                v = {
                    "code": "OUTSIDE_VILLAGE_CONSTRUCTION_BOUNDARY",
                    "target_id": c["parcel_id"],
                    "target_kind": "collective_commercial",
                    "outside_area_m2": round(float(diff.area), 2),
                    "message": f"集体经营性建设用地 {c['parcel_id']} 超出村庄建设边界 {diff.area:.2f} m²。",
                }
                boundary_violations.append(v)
                all_violations.append(v)

        out_union = unary_union(outside_geoms) if outside_geoms else None
        out_area = round(float(out_union.area), 2) if out_union is not None else 0.0
        out_gj = safe_geojson_output(plane, out_union) if (plane is not None and out_union is not None) else None
        if out_gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": out_gj,
                "properties": {
                    "layer": "outside_village_boundary",
                    "outside_area_m2": out_area,
                },
            })
        boundary_check = {
            "status": "blocked" if boundary_violations else "ok",
            "reason_code": "OUTSIDE_VILLAGE_CONSTRUCTION_BOUNDARY" if boundary_violations else "OK",
            "village_boundary_area_m2": round(float(vb_proj.area), 2),
            "checked_parcel_count": geom_checked_count,
            "outside_area_m2": out_area,
            "outside_geojson": out_gj,
            "violations": boundary_violations,
        }

    # ------------------------------------------------------------------
    # 2. Homestead Cap, Floors, Height, Category Policy & 一户一宅
    # ------------------------------------------------------------------
    hs_violations: list[dict[str, Any]] = []
    household_counts: dict[str, list[str]] = {}
    new_homestead_count = 0
    max_fp_m2: float | None = None
    max_obs_height_m: float | None = None
    total_homestead_area = 0.0

    for h in parsed_homesteads:
        hid = h["homestead_id"]
        fp = h["footprint_m2"]
        fl = h["floors"]
        hm = h["height_m"]
        if fp is not None:
            total_homestead_area += fp
            max_fp_m2 = fp if max_fp_m2 is None else max(max_fp_m2, fp)
        if hm is not None:
            max_obs_height_m = hm if max_obs_height_m is None else max(max_obs_height_m, hm)
        if h["is_new"]:
            new_homestead_count += 1
            if not policy["allow_new_homestead"]:
                v = {
                    "code": "BANQIAN_NO_NEW_HOMESTEAD",
                    "target_id": hid,
                    "message": f"搬迁撤并类村庄禁止新增永久性宅基地（{hid}）。",
                }
                hs_violations.append(v)
                all_violations.append(v)
        if h["household_id"]:
            household_counts.setdefault(h["household_id"], []).append(hid)
        if fp is not None and fp > cap_m2 + 1e-6:
            v = {
                "code": "HOMESTEAD_FOOTPRINT_EXCEEDS_CAP",
                "target_id": hid,
                "measured_m2": fp,
                "cap_m2": cap_m2,
                "message": f"宅基地 {hid} 占地 {fp:.2f} m² 超过上限 {cap_m2:.1f} m²。",
            }
            hs_violations.append(v)
            all_violations.append(v)
        if fl is not None and fl > eff_max_floors:
            v = {
                "code": "HOMESTEAD_FLOORS_EXCEEDS_CAP",
                "target_id": hid,
                "measured_floors": fl,
                "max_floors": eff_max_floors,
                "message": f"宅基地农房 {hid} 层数 {fl} 层超过上限 {eff_max_floors} 层。",
            }
            hs_violations.append(v)
            all_violations.append(v)
        if hm is not None and hm > eff_max_height_m + 1e-6:
            code = "TESE_BAOHU_HEIGHT_EXCEEDS_10M" if cat_key == "tese_baohu" else "HOMESTEAD_HEIGHT_EXCEEDS_CAP"
            v = {
                "code": code,
                "target_id": hid,
                "measured_height_m": hm,
                "max_height_m": eff_max_height_m,
                "message": f"农房 {hid} 高度 {hm:.2f} m 超过{policy['label']}限高 {eff_max_height_m:.1f} m。",
            }
            hs_violations.append(v)
            all_violations.append(v)

        if plane is not None and h["proj_geom"] is not None:
            hgj = safe_geojson_output(plane, h["proj_geom"])
            if hgj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": hgj,
                    "properties": {
                        "layer": "rural_homestead",
                        "homestead_id": hid,
                        "household_id": h["household_id"],
                        "footprint_m2": fp,
                        "height_m": hm,
                        "is_new": h["is_new"],
                    },
                })

    duplicate_households = [
        {"household_id": hhid, "homestead_ids": hids, "count": len(hids)}
        for hhid, hids in sorted(household_counts.items())
        if len(hids) > 1
    ]
    for dup in duplicate_households:
        v = {
            "code": "VIOLATE_ONE_HOUSEHOLD_ONE_HOMESTEAD",
            "target_id": dup["household_id"],
            "homestead_ids": dup["homestead_ids"],
            "message": f"农户 {dup['household_id']} 登记 {dup['count']} 处宅基地，违反“一户一宅”规定。",
        }
        hs_violations.append(v)
        all_violations.append(v)

    # Heritage preservation requirement for `tese_baohu`
    if policy["require_heritage_lock"]:
        if int(heritage_demolition_count or 0) > 0:
            v = {
                "code": "HERITAGE_DEMOLITION_FORBIDDEN",
                "demolition_count": int(heritage_demolition_count),
                "message": f"特色保护类村庄禁止拆除传统/历史建筑（检测到 {int(heritage_demolition_count)} 处）。",
            }
            hs_violations.append(v)
            all_violations.append(v)
        if heritage_preserved is False:
            v = {
                "code": "HERITAGE_PRESERVATION_REQUIRED",
                "message": "特色保护类村庄必须落实历史风貌与传统建筑保护承诺。",
            }
            hs_violations.append(v)
            all_violations.append(v)

    homestead_status = (
        "blocked"
        if hs_violations
        else ("ok" if parsed_homesteads else "insufficient_data")
    )
    homestead_check = {
        "status": homestead_status,
        "homestead_count": len(parsed_homesteads),
        "new_homestead_count": new_homestead_count,
        "homestead_cap_m2": cap_m2,
        "max_floors": eff_max_floors,
        "max_height_m": eff_max_height_m,
        "max_homestead_footprint_m2": max_fp_m2,
        "max_observed_height_m": max_obs_height_m,
        "duplicate_households": duplicate_households,
        "violations": hs_violations,
    }

    # ------------------------------------------------------------------
    # 3. Farmland Requisition-Compensation Balance (耕地占补平衡)
    # ------------------------------------------------------------------
    fb_violations: list[dict[str, Any]] = []
    occ_perm = max(0.0, float(occupied_permanent_farmland_m2 or 0.0))
    if occ_perm > 1e-6:
        v = {
            "code": "ENCROACH_PERMANENT_FARMLAND",
            "occupied_permanent_farmland_m2": round(occ_perm, 2),
            "message": f"严禁占用永久基本农田（当前占用 {occ_perm:.2f} m²）。",
        }
        fb_violations.append(v)
        all_violations.append(v)

    occ_farm = _opt_float(occupied_farmland_m2)
    sup_farm = _opt_float(supplemented_farmland_m2)
    net_balance: float | None = None
    if occ_farm is not None and sup_farm is not None:
        if occ_farm < 0.0 or sup_farm < 0.0:
            raise ValueError("耕地占用与补充面积不得为负数。")
        net_balance = round(sup_farm - occ_farm, 2)
        if net_balance < -1e-6:
            v = {
                "code": "FARMLAND_BALANCE_DEFICIT",
                "occupied_farmland_m2": round(occ_farm, 2),
                "supplemented_farmland_m2": round(sup_farm, 2),
                "net_balance_m2": net_balance,
                "message": f"耕地占补不平衡：占用 {occ_farm:.2f} m² > 补充 {sup_farm:.2f} m²（缺口 {abs(net_balance):.2f} m²）。",
            }
            fb_violations.append(v)
            all_violations.append(v)
        fb_status = "blocked" if fb_violations else "ok"
    else:
        fb_status = "blocked" if fb_violations else "insufficient_data"

    farmland_balance = {
        "status": fb_status,
        "occupied_farmland_m2": round(occ_farm, 2) if occ_farm is not None else None,
        "supplemented_farmland_m2": round(sup_farm, 2) if sup_farm is not None else None,
        "net_balance_m2": net_balance,
        "occupied_permanent_farmland_m2": round(occ_perm, 2),
        "violations": fb_violations,
    }

    # ------------------------------------------------------------------
    # 4. Collective Commercial Construction Land (集体经营性建设用地)
    # ------------------------------------------------------------------
    cc_area_from_parcels = sum(c["area_m2"] for c in parsed_cc)
    if collective_commercial_area_m2 is not None and _num(collective_commercial_area_m2):
        cc_area = round(float(collective_commercial_area_m2), 2)
    else:
        cc_area = round(cc_area_from_parcels, 2)

    village_const_area = (
        round(float(vb_proj.area), 2)
        if vb_proj is not None
        else (round(total_homestead_area + cc_area, 2) if (total_homestead_area + cc_area) > 0 else None)
    )
    cc_ratio_pct = (
        round((cc_area / village_const_area) * 100.0, 2)
        if (village_const_area is not None and village_const_area > 0)
        else None
    )

    cc_violations: list[dict[str, Any]] = []
    if cat_key == "banqian_chebing" and cc_area > 0.1:
        v = {
            "code": "BANQIAN_NO_COLLECTIVE_COMMERCIAL",
            "area_m2": cc_area,
            "message": f"搬迁撤并类村庄禁止新增集体经营性建设用地（当前 {cc_area:.2f} m²）。",
        }
        cc_violations.append(v)
        all_violations.append(v)
    elif cc_ratio_pct is not None and cc_ratio_pct > max_cc_ratio + 1e-6:
        v = {
            "code": "COLLECTIVE_COMMERCIAL_RATIO_EXCEEDED",
            "ratio_pct": cc_ratio_pct,
            "max_ratio_pct": max_cc_ratio,
            "message": f"集体经营性建设用地占比 {cc_ratio_pct:.2f}% 超过上限 {max_cc_ratio:.1f}%。",
        }
        cc_violations.append(v)
        all_violations.append(v)

    collective_commercial = {
        "status": "blocked" if cc_violations else ("ok" if village_const_area is not None else "insufficient_data"),
        "area_m2": cc_area,
        "village_construction_area_m2": village_const_area,
        "ratio_pct": cc_ratio_pct,
        "max_ratio_pct": max_cc_ratio,
        "violations": cc_violations,
    }

    # ------------------------------------------------------------------
    # 5. Rural Public Service, Sewage & Waste Facility Checklist
    # ------------------------------------------------------------------
    if facilities_checklist is None:
        fac_result: dict[str, Any] = {
            "status": "insufficient_data",
            "completed_count": 0,
            "total_count": len(RURAL_FACILITY_ITEMS),
            "missing_items": list(RURAL_FACILITY_ITEMS.keys()),
            "items": [
                {"key": k, "label": lbl, "present": None}
                for k, lbl in RURAL_FACILITY_ITEMS.items()
            ],
        }
    else:
        items_out = []
        missing_items = []
        completed = 0
        for k, lbl in RURAL_FACILITY_ITEMS.items():
            val = bool(facilities_checklist.get(k, False))
            items_out.append({"key": k, "label": lbl, "present": val})
            if val:
                completed += 1
            else:
                missing_items.append(k)
        fac_result = {
            "status": "ok" if not missing_items else "warning",
            "completed_count": completed,
            "total_count": len(RURAL_FACILITY_ITEMS),
            "missing_items": missing_items,
            "items": items_out,
        }

    # ------------------------------------------------------------------
    # 6. Overall Statutory Determination
    # ------------------------------------------------------------------
    if all_violations:
        overall_status = "blocked"
        reason_code = str(all_violations[0]["code"])
    elif (
        boundary_check["status"] == "ok"
        or homestead_check["status"] == "ok"
        or farmland_balance["status"] == "ok"
    ):
        overall_status = "ok"
        reason_code = "OK"
    else:
        overall_status = "insufficient_data"
        reason_code = "INSUFFICIENT_VILLAGE_INPUTS"

    return {
        "operator_rev": RURAL_VILLAGE_REV,
        "analysis_crs": crs_str,
        "status": overall_status,
        "reason_code": reason_code,
        "village_name": vname,
        "village_category": cat_key,
        "village_category_label": policy["label"],
        "category_policy": {
            "allow_new_homestead": policy["allow_new_homestead"],
            "default_max_height_m": policy["default_max_height_m"],
            "default_max_floors": policy["default_max_floors"],
            "default_collective_commercial_max_pct": policy["default_collective_commercial_max_pct"],
            "require_heritage_lock": policy["require_heritage_lock"],
            "policy_note": policy["policy_note"],
        },
        "boundary_check": boundary_check,
        "homestead_check": homestead_check,
        "farmland_balance": farmland_balance,
        "collective_commercial": collective_commercial,
        "facilities_checklist": fac_result,
        "violations": all_violations,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }


class RuralVillagePlanStore:
    """Persists Rural Village Plan receipts strictly inside <project_dir>/harness-proposals.duckdb."""

    def __init__(self, folder: Path | str, project_id: str):
        self.folder = Path(folder)
        self.project_id = _check_ref(project_id, "INVALID_PROJECT_ID")

    def save_plan(
        self,
        *,
        request_payload: dict[str, Any],
        result: dict[str, Any],
        boundary_revision: str | None = None,
        project_version: int | None = None,
        register_tree: bool = False,
    ) -> dict[str, Any]:
        plan_id = f"rvp_{uuid4().hex[:12]}"
        now = _now_iso()
        tree_node_id: str | None = None

        if register_tree:
            # Keep 100% compatible with ALLOWED_SKILLS in harness_sp1/store.py
            tree_skill = "rural_village_plan" if "rural_village_plan" in ALLOWED_SKILLS else "renewal_variants"
            snap_digest = digest([
                self.project_id,
                result.get("village_name"),
                result.get("village_category"),
                result.get("status"),
                result.get("reason_code"),
            ])
            hs = result.get("homestead_check") or {}
            fb = result.get("farmland_balance") or {}
            cc = result.get("collective_commercial") or {}
            node = ProposalTreeStore(self.folder, self.project_id).register_node(
                skill_id=tree_skill,
                run_ref=plan_id,
                title=f"村庄规划 · {result.get('village_name')}（{result.get('village_category_label')}）"[:120],
                branch_label=f"rural-{result.get('village_category')}",
                snapshot_digest=snap_digest,
                boundary_revision=boundary_revision,
                project_version=project_version,
                origin="human",
                status="saved" if result.get("status") == "ok" else str(result.get("status") or "blocked"),
                metrics={
                    "homestead_count": hs.get("homestead_count"),
                    "max_homestead_footprint_m2": hs.get("max_homestead_footprint_m2"),
                    "farmland_balance_net_m2": fb.get("net_balance_m2"),
                    "collective_commercial_ratio_pct": cc.get("ratio_pct"),
                },
                payload={
                    "domain_skill": "rural_village_plan",
                    "plan_id": plan_id,
                    "village_name": result.get("village_name"),
                    "village_category": result.get("village_category"),
                    "server_verified": True,
                },
            )
            tree_node_id = node["node_id"]

        with _DB_LOCK:
            path = _db_path(self.folder)
            with closing(duckdb.connect(str(path), config=_DB_CONFIG)) as db:
                _init_rural_tables(db)
                db.execute(
                    """
                    INSERT INTO rural_village_plans(
                        project_id, plan_id, village_name, village_category, status, reason_code,
                        analysis_crs, boundary_revision, project_version,
                        request_json, result_json, tree_node_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        self.project_id,
                        plan_id,
                        str(result.get("village_name") or "")[:120],
                        str(result.get("village_category") or "")[:40],
                        str(result.get("status") or "insufficient_data")[:32],
                        str(result.get("reason_code") or "")[:64],
                        result.get("analysis_crs"),
                        boundary_revision,
                        project_version,
                        _encode(request_payload),
                        _encode(result),
                        tree_node_id,
                        now,
                    ],
                )
        return {
            "plan_id": plan_id,
            "tree_node_id": tree_node_id,
            "created_at": now,
        }

    def list_plans(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = parse_store_limit(limit, default=None)
        with _DB_LOCK:
            path = _db_path(self.folder)
            if not path.exists():
                return []
            with closing(duckdb.connect(str(path), read_only=True, config=_DB_CONFIG)) as db:
                if not _table_exists_ro(db, "rural_village_plans"):
                    return []
                rows = db.execute(
                    """
                    SELECT plan_id, village_name, village_category, status, reason_code,
                           analysis_crs, boundary_revision, project_version,
                           result_json, tree_node_id, created_at
                    FROM rural_village_plans
                    WHERE project_id = ?
                    ORDER BY created_at DESC, plan_id DESC
                    LIMIT ?
                    """,
                    [self.project_id, cap],
                ).fetchall()
                return [
                    {
                        "plan_id": r[0],
                        "village_name": r[1],
                        "village_category": r[2],
                        "status": r[3],
                        "reason_code": r[4],
                        "analysis_crs": r[5],
                        "boundary_revision": r[6],
                        "project_version": r[7],
                        "result": json.loads(r[8]),
                        "tree_node_id": r[9],
                        "created_at": r[10],
                    }
                    for r in rows
                ]
