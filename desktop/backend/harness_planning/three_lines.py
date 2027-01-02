"""Three-Lines ('三区三线') & Territorial Spatial Land-Use Classification Compliance Solver.

Statutory controls implemented:
1. Permanent Basic Farmland (`permanent_farmland` 永久基本农田): overlap > 0.1 m² -> hard `blocked`.
2. Ecological Protection Redline (`ecological_redline` 生态保护红线): overlap > 0.1 m² -> hard `blocked`.
3. Urban Development Boundary (`urban_development_boundary` 城镇开发边界): construction outside
   > 0.1 m² -> `blocked`, unless explicitly exempted as `rural_village` or `linear_infrastructure`.
4. Honest missing-layer guarantee: any statutory layer neither supplied nor present in
   `workspace.duckdb` is strictly reported as `insufficient_data` (NEVER `ok`!).
5. National Land-Use Compatibility Matrix reusing `GB_LANDUSE_CATALOG` from
   `src.core.spatial_engine_v2` plus Ministry of Natural Resources GB land-use codes
   (`07` 居住, `08` 公服, `09` 商服, `10`/`1001`/`1002`/`1003` 工矿, `11` 仓储, `14` 绿地).
"""
from __future__ import annotations

from typing import Any

from shapely.geometry import LineString
from shapely.ops import nearest_points, unary_union

from desktop.backend.harness_planning import (
    LEGAL_DISCLAIMER,
    build_analysis_plane,
    extract_geometries,
    safe_geojson_output,
)
from desktop.backend.harness_r0.spatial import _GEOM_ERRORS
from src.core.spatial_engine_v2 import GB_LANDUSE_CATALOG

THREE_LINES_REV = "l4-three-lines.v1"
OVERLAP_TOLERANCE_M2 = 0.1

# Map GB_LANDUSE_CATALOG desktop keys & legacy urban codes -> national territorial GB codes
_LEGACY_TO_GB_CODE: dict[str, str] = {
    "R": "07",
    "R1": "0701",
    "R2": "0701",
    "R3": "0702",
    "A": "08",
    "A2": "0803",
    "A3": "0804",
    "A5": "0806",
    "B": "09",
    "B1": "0901",
    "B2": "0902",
    "B1B2": "0901",
    "B4": "0901",
    "M": "10",
    "M1": "1001",
    "M2": "1002",
    "M3": "1003",
    "W": "11",
    "S": "12",
    "G": "14",
    "G1": "1401",
    "G2": "1402",
    "MIX": "07",
}

NATIONAL_LANDUSE_LABELS: dict[str, str] = {
    "01": "耕地",
    "03": "林地",
    "07": "居住用地",
    "0701": "城镇住宅用地",
    "0702": "城镇社区服务设施用地",
    "0703": "农村宅基地",
    "08": "公共管理与公共服务用地",
    "0803": "文化用地",
    "0804": "教育用地",
    "0806": "医疗卫生用地",
    "09": "商业服务业用地",
    "0901": "商业用地",
    "0902": "商务金融用地",
    "10": "工矿用地",
    "1001": "一类工业用地",
    "1002": "二类工业用地",
    "1003": "三类工业用地",
    "11": "仓储用地",
    "12": "交通运输用地",
    "14": "绿地与开敞空间用地",
    "1401": "公园绿地",
    "1402": "防护绿地",
    "17": "陆地水域",
}


def normalize_landuse_code(raw_code: Any) -> dict[str, Any]:
    """Normalize a land-use code against `GB_LANDUSE_CATALOG` and national GB codes."""
    raw = str(raw_code or "").strip().upper()
    if not raw:
        return {
            "raw": "",
            "gb_code": "",
            "major_code": "",
            "catalog_key": None,
            "label": "未分类用地",
            "sensitivity": "neutral",
        }
    catalog_key = raw if raw in GB_LANDUSE_CATALOG else None
    if catalog_key:
        gb_code = _LEGACY_TO_GB_CODE.get(catalog_key, "07")
        label = str(GB_LANDUSE_CATALOG[catalog_key]["label"])
    elif raw in _LEGACY_TO_GB_CODE:
        gb_code = _LEGACY_TO_GB_CODE[raw]
        label = NATIONAL_LANDUSE_LABELS.get(gb_code, raw)
    else:
        gb_code = raw
        label = NATIONAL_LANDUSE_LABELS.get(gb_code) or NATIONAL_LANDUSE_LABELS.get(gb_code[:2], f"用地代码 {raw}")

    major = gb_code[:2]
    if major in ("07", "08"):
        sensitivity = "sensitive_living"
    elif gb_code in ("1003",):
        sensitivity = "heavy_industrial"
    elif gb_code in ("1002", "10"):
        sensitivity = "medium_industrial"
    elif gb_code == "1001":
        sensitivity = "light_industrial"
    elif major == "11":
        sensitivity = "warehouse_logistics"
    elif major == "14":
        sensitivity = "green_open"
    elif major == "09":
        sensitivity = "commercial"
    else:
        sensitivity = "neutral"

    return {
        "raw": raw,
        "gb_code": gb_code,
        "major_code": major,
        "catalog_key": catalog_key,
        "label": label,
        "sensitivity": sensitivity,
    }


def _pair_incompatibility(info_a: dict[str, Any], info_b: dict[str, Any], dist_m: float) -> dict[str, Any] | None:
    """Evaluate statutory buffer/compatibility rules between two land-use classifications."""
    sa, sb = info_a["sensitivity"], info_b["sensitivity"]
    pair = {sa, sb}
    if "sensitive_living" not in pair:
        return None
    other = sb if sa == "sensitive_living" else sa
    if other == "heavy_industrial" and dist_m < 50.0:
        return {
            "severity": "blocked",
            "min_required_m": 50.0,
            "code": "LANDUSE_INCOMPATIBLE_HEAVY_INDUSTRIAL",
            "message": "居住/公服敏感用地与三类重工业用地间距不足 50m，存在严重邻避冲突。",
        }
    if other == "medium_industrial" and dist_m < 30.0:
        return {
            "severity": "blocked",
            "min_required_m": 30.0,
            "code": "LANDUSE_INCOMPATIBLE_INDUSTRIAL_RESIDENTIAL",
            "message": "居住/公服敏感用地与二类/常规工矿用地间距不足 30m，违反用地兼容管控要求。",
        }
    if other == "warehouse_logistics" and dist_m < 20.0:
        return {
            "severity": "warning",
            "min_required_m": 20.0,
            "code": "LANDUSE_BUFFER_WARNING_WAREHOUSE",
            "message": "居住/公服敏感用地与仓储物流用地间距不足 20m，建议增设防护绿带。",
        }
    if other == "light_industrial" and dist_m < 15.0:
        return {
            "severity": "warning",
            "min_required_m": 15.0,
            "code": "LANDUSE_BUFFER_WARNING_LIGHT_INDUSTRIAL",
            "message": "居住/公服敏感用地与一类工业用地间距不足 15m，建议加强噪声与交通隔离。",
        }
    return None


def _parse_parcel_list(raw_parcels: list[dict[str, Any]], *, default_prefix: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_parcels or []):
        if not isinstance(item, dict):
            continue
        geom_raw = item.get("geometry", item)
        try:
            geoms = extract_geometries(geom_raw, allowed_kinds=("Polygon", "MultiPolygon"))
        except _GEOM_ERRORS:
            continue
        if not geoms:
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        pid = str(
            item.get("parcel_id")
            or item.get("parcel_ref")
            or item.get("id")
            or props.get("parcel_id")
            or f"{default_prefix}_{idx + 1}"
        ).strip()
        name = str(item.get("name") or props.get("name") or pid).strip()[:120]
        raw_lu = item.get("landuse_code") or props.get("landuse_code") or props.get("gb_code") or ""
        exemption = item.get("exemption") or props.get("exemption")
        if exemption is not None:
            exemption = str(exemption).strip().lower()
        out.append({
            "parcel_id": pid,
            "name": name,
            "landuse": normalize_landuse_code(raw_lu),
            "exemption": exemption,
            "wgs_geom": unary_union(geoms) if len(geoms) > 1 else geoms[0],
        })
    return out


def _extract_layer_union(raw_layer: Any):
    if raw_layer is None:
        return None
    geoms = extract_geometries(raw_layer, allowed_kinds=("Polygon", "MultiPolygon"))
    if not geoms:
        return None
    return unary_union(geoms)


def solve_three_lines_compliance(
    parcels: list[dict[str, Any]],
    *,
    redline_layers: dict[str, Any] | None = None,
    surrounding_landuse: list[dict[str, Any]] | None = None,
    project_type: str = "urban_construction",
    analysis_crs: str | None = None,
) -> dict[str, Any]:
    """Check proposed parcels against Three-Lines statutory layers and GB land-use compatibility."""
    parsed_parcels = _parse_parcel_list(parcels, default_prefix="parcel")
    parsed_surr = _parse_parcel_list(surrounding_landuse or [], default_prefix="surr")
    layers = redline_layers if isinstance(redline_layers, dict) else {}

    pf_wgs = _extract_layer_union(layers.get("permanent_farmland"))
    eco_wgs = _extract_layer_union(layers.get("ecological_redline"))
    udb_wgs = _extract_layer_union(layers.get("urban_development_boundary"))

    catalog_codes = sorted(GB_LANDUSE_CATALOG.keys())

    if not parsed_parcels:
        return {
            "operator_rev": THREE_LINES_REV,
            "analysis_crs": None,
            "status": "insufficient_data",
            "reason_code": "NO_PARCELS_PROVIDED",
            "parcel_count": 0,
            "checks": {
                "permanent_farmland": {
                    "status": "insufficient_data",
                    "reason_code": "NO_PARCELS_PROVIDED",
                    "overlap_area_m2": None,
                    "overlap_geojson": None,
                },
                "ecological_redline": {
                    "status": "insufficient_data",
                    "reason_code": "NO_PARCELS_PROVIDED",
                    "overlap_area_m2": None,
                    "overlap_geojson": None,
                },
                "urban_development_boundary": {
                    "status": "insufficient_data",
                    "reason_code": "NO_PARCELS_PROVIDED",
                    "outside_area_m2": None,
                    "exempt": False,
                    "outside_geojson": None,
                },
            },
            "landuse_compatibility": {
                "status": "insufficient_data",
                "checked_parcels": 0,
                "conflict_count": 0,
                "warning_count": 0,
                "conflicts": [],
                "catalog_codes": catalog_codes,
            },
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "disclaimer": LEGAL_DISCLAIMER,
        }

    geom_pool = [p["wgs_geom"] for p in parsed_parcels] + [s["wgs_geom"] for s in parsed_surr]
    for g in (pf_wgs, eco_wgs, udb_wgs):
        if g is not None:
            geom_pool.append(g)

    plane = build_analysis_plane(geom_pool, crs="EPSG:4326", analysis_crs=analysis_crs)

    for p in parsed_parcels:
        p["proj_geom"] = plane.project(p["wgs_geom"])
        p["area_m2"] = round(float(p["proj_geom"].area), 3)
    for s in parsed_surr:
        s["proj_geom"] = plane.project(s["wgs_geom"])

    proposed_union = unary_union([p["proj_geom"] for p in parsed_parcels])
    overlay_features: list[dict[str, Any]] = []

    for p in parsed_parcels:
        gj = safe_geojson_output(plane, p["proj_geom"])
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "proposed_parcel",
                    "parcel_id": p["parcel_id"],
                    "name": p["name"],
                    "landuse_code": p["landuse"]["gb_code"],
                    "landuse_label": p["landuse"]["label"],
                    "area_m2": p["area_m2"],
                },
            })

    # 1. Permanent Basic Farmland (永久基本农田)
    if pf_wgs is None:
        pf_check: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_PERMANENT_FARMLAND_LAYER",
            "overlap_area_m2": None,
            "raw_overlap_area_m2": None,
            "tolerance_m2": OVERLAP_TOLERANCE_M2,
            "tolerance_applied": False,
            "overlap_geojson": None,
            "parcel_overlaps": [],
        }
    else:
        pf_proj = plane.project(pf_wgs)
        inter = proposed_union.intersection(pf_proj)
        raw_ov = float(inter.area)
        ov_area = round(raw_ov, 3)
        parcel_overlaps = []
        for p in parsed_parcels:
            pi = p["proj_geom"].intersection(pf_proj)
            if pi.area > OVERLAP_TOLERANCE_M2:
                parcel_overlaps.append({"parcel_id": p["parcel_id"], "overlap_area_m2": round(float(pi.area), 3)})
        ov_gj = safe_geojson_output(plane, inter) if ov_area > OVERLAP_TOLERANCE_M2 else None
        if ov_area > OVERLAP_TOLERANCE_M2:
            pf_check = {
                "status": "blocked",
                "reason_code": "ENCROACH_PERMANENT_FARMLAND",
                "overlap_area_m2": ov_area,
                "raw_overlap_area_m2": round(raw_ov, 6),
                "tolerance_m2": OVERLAP_TOLERANCE_M2,
                "tolerance_applied": False,
                "overlap_geojson": ov_gj,
                "parcel_overlaps": parcel_overlaps,
            }
            if ov_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": ov_gj,
                    "properties": {
                        "layer": "permanent_farmland_encroachment",
                        "reason_code": "ENCROACH_PERMANENT_FARMLAND",
                        "overlap_area_m2": ov_area,
                    },
                })
        else:
            pf_check = {
                "status": "ok",
                "reason_code": "OK",
                "overlap_area_m2": 0.0,
                "raw_overlap_area_m2": round(raw_ov, 6),
                "tolerance_m2": OVERLAP_TOLERANCE_M2,
                "tolerance_applied": raw_ov > 0.0,
                "overlap_geojson": None,
                "parcel_overlaps": [],
            }

    # 2. Ecological Protection Redline (生态保护红线)
    if eco_wgs is None:
        eco_check: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_ECOLOGICAL_REDLINE_LAYER",
            "overlap_area_m2": None,
            "raw_overlap_area_m2": None,
            "tolerance_m2": OVERLAP_TOLERANCE_M2,
            "tolerance_applied": False,
            "overlap_geojson": None,
            "parcel_overlaps": [],
        }
    else:
        eco_proj = plane.project(eco_wgs)
        inter = proposed_union.intersection(eco_proj)
        raw_ov = float(inter.area)
        ov_area = round(raw_ov, 3)
        parcel_overlaps = []
        for p in parsed_parcels:
            pi = p["proj_geom"].intersection(eco_proj)
            if pi.area > OVERLAP_TOLERANCE_M2:
                parcel_overlaps.append({"parcel_id": p["parcel_id"], "overlap_area_m2": round(float(pi.area), 3)})
        ov_gj = safe_geojson_output(plane, inter) if ov_area > OVERLAP_TOLERANCE_M2 else None
        if ov_area > OVERLAP_TOLERANCE_M2:
            eco_check = {
                "status": "blocked",
                "reason_code": "ENCROACH_ECOLOGICAL_REDLINE",
                "overlap_area_m2": ov_area,
                "raw_overlap_area_m2": round(raw_ov, 6),
                "tolerance_m2": OVERLAP_TOLERANCE_M2,
                "tolerance_applied": False,
                "overlap_geojson": ov_gj,
                "parcel_overlaps": parcel_overlaps,
            }
            if ov_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": ov_gj,
                    "properties": {
                        "layer": "ecological_redline_encroachment",
                        "reason_code": "ENCROACH_ECOLOGICAL_REDLINE",
                        "overlap_area_m2": ov_area,
                    },
                })
        else:
            eco_check = {
                "status": "ok",
                "reason_code": "OK",
                "overlap_area_m2": 0.0,
                "raw_overlap_area_m2": round(raw_ov, 6),
                "tolerance_m2": OVERLAP_TOLERANCE_M2,
                "tolerance_applied": raw_ov > 0.0,
                "overlap_geojson": None,
                "parcel_overlaps": [],
            }

    # 3. Urban Development Boundary (城镇开发边界)
    proj_type_clean = str(project_type or "urban_construction").strip().lower()
    proj_exempt = proj_type_clean in ("rural_village", "linear_infrastructure")
    if udb_wgs is None:
        udb_check: dict[str, Any] = {
            "status": "insufficient_data",
            "reason_code": "MISSING_URBAN_DEV_BOUNDARY_LAYER",
            "outside_area_m2": None,
            "exempt": proj_exempt,
            "outside_geojson": None,
            "outside_parcels": [],
        }
    else:
        udb_proj = plane.project(udb_wgs)
        outside_geoms = []
        outside_parcels = []
        all_exempt = True
        for p in parsed_parcels:
            p_exempt = proj_exempt or (p["exemption"] in ("rural_village", "linear_infrastructure"))
            if not p_exempt:
                all_exempt = False
            diff = p["proj_geom"].difference(udb_proj)
            if diff.area > OVERLAP_TOLERANCE_M2 and not p_exempt:
                outside_geoms.append(diff)
                outside_parcels.append({
                    "parcel_id": p["parcel_id"],
                    "outside_area_m2": round(float(diff.area), 3),
                })
        if outside_geoms:
            out_union = unary_union(outside_geoms)
            out_area = round(float(out_union.area), 3)
            out_gj = safe_geojson_output(plane, out_union)
            udb_check = {
                "status": "blocked",
                "reason_code": "OUTSIDE_URBAN_DEV_BOUNDARY",
                "outside_area_m2": out_area,
                "exempt": False,
                "outside_geojson": out_gj,
                "outside_parcels": outside_parcels,
            }
            if out_gj is not None:
                overlay_features.append({
                    "type": "Feature",
                    "geometry": out_gj,
                    "properties": {
                        "layer": "outside_urban_dev_boundary",
                        "reason_code": "OUTSIDE_URBAN_DEV_BOUNDARY",
                        "outside_area_m2": out_area,
                    },
                })
        else:
            raw_out = proposed_union.difference(udb_proj)
            raw_out_area = float(raw_out.area)
            udb_check = {
                "status": "ok",
                "reason_code": "EXEMPT_RURAL_OR_LINEAR_INFRASTRUCTURE" if (all_exempt and raw_out_area > OVERLAP_TOLERANCE_M2) else "OK",
                "outside_area_m2": round(raw_out_area, 3) if raw_out_area > OVERLAP_TOLERANCE_M2 else 0.0,
                "raw_outside_area_m2": round(raw_out_area, 6),
                "tolerance_m2": OVERLAP_TOLERANCE_M2,
                "tolerance_applied": 0.0 < raw_out_area <= OVERLAP_TOLERANCE_M2,
                "exempt": all_exempt,
                "outside_geojson": None,
                "outside_parcels": [],
            }

    # 4. Land-Use Compatibility Matrix (proposed-vs-proposed + proposed-vs-surrounding)
    conflicts: list[dict[str, Any]] = []
    combined_for_compat = [(p, "proposed") for p in parsed_parcels] + [(s, "surrounding") for s in parsed_surr]
    for i in range(len(parsed_parcels)):
        pa = parsed_parcels[i]
        if not pa["landuse"]["gb_code"]:
            continue
        for j in range(i + 1, len(combined_for_compat)):
            pb, pb_role = combined_for_compat[j]
            if not pb["landuse"]["gb_code"]:
                continue
            dist_m = float(pa["proj_geom"].distance(pb["proj_geom"]))
            issue = _pair_incompatibility(pa["landuse"], pb["landuse"], dist_m)
            if issue is not None:
                p1, p2 = nearest_points(pa["proj_geom"], pb["proj_geom"])
                seg = (
                    LineString([(pa["proj_geom"].centroid.x, pa["proj_geom"].centroid.y),
                                (pb["proj_geom"].centroid.x, pb["proj_geom"].centroid.y)])
                    if p1.distance(p2) < 1e-4
                    else LineString([(p1.x, p1.y), (p2.x, p2.y)])
                )
                seg_gj = safe_geojson_output(plane, seg)
                row = {
                    "parcel_a": pa["parcel_id"],
                    "code_a": pa["landuse"]["gb_code"],
                    "label_a": pa["landuse"]["label"],
                    "parcel_b": pb["parcel_id"],
                    "code_b": pb["landuse"]["gb_code"],
                    "label_b": pb["landuse"]["label"],
                    "target_role": pb_role,
                    "distance_m": round(dist_m, 3),
                    "min_required_m": issue["min_required_m"],
                    "severity": issue["severity"],
                    "code": issue["code"],
                    "message": issue["message"],
                }
                conflicts.append(row)
                if seg_gj is not None:
                    overlay_features.append({
                        "type": "Feature",
                        "geometry": seg_gj,
                        "properties": {
                            "layer": "landuse_incompatibility",
                            **row,
                        },
                    })

    hard_lu_conflicts = [c for c in conflicts if c["severity"] == "blocked"]
    warn_lu_conflicts = [c for c in conflicts if c["severity"] == "warning"]
    coded_count = sum(1 for p in parsed_parcels if p["landuse"]["gb_code"])
    if hard_lu_conflicts:
        lu_status = "blocked"
    elif coded_count == 0:
        lu_status = "insufficient_data"
    else:
        lu_status = "ok"

    # 5. Overall Status (STRICT honest missing-layer rule: missing statutory layer NEVER yields `ok`!)
    redline_statuses = [pf_check["status"], eco_check["status"], udb_check["status"]]
    if "blocked" in redline_statuses or lu_status == "blocked":
        overall_status = "blocked"
        if pf_check["status"] == "blocked":
            reason_code = "ENCROACH_PERMANENT_FARMLAND"
        elif eco_check["status"] == "blocked":
            reason_code = "ENCROACH_ECOLOGICAL_REDLINE"
        elif udb_check["status"] == "blocked":
            reason_code = "OUTSIDE_URBAN_DEV_BOUNDARY"
        else:
            reason_code = "LANDUSE_INCOMPATIBILITY"
    elif "insufficient_data" in redline_statuses:
        overall_status = "insufficient_data"
        reason_code = "MISSING_STATUTORY_REDLINE_LAYERS"
    else:
        overall_status = "ok"
        reason_code = "OK"

    total_redline_overlap_m2 = round(
        float(pf_check["overlap_area_m2"] or 0.0) + float(eco_check["overlap_area_m2"] or 0.0),
        3,
    ) if (pf_check["overlap_area_m2"] is not None or eco_check["overlap_area_m2"] is not None) else None
    raw_total_redline_overlap_m2 = round(
        float(pf_check["raw_overlap_area_m2"] or 0.0) + float(eco_check["raw_overlap_area_m2"] or 0.0),
        6,
    ) if (pf_check["raw_overlap_area_m2"] is not None or eco_check["raw_overlap_area_m2"] is not None) else None

    return {
        "operator_rev": THREE_LINES_REV,
        "analysis_crs": plane.dst.to_string(),
        "status": overall_status,
        "reason_code": reason_code,
        "project_type": proj_type_clean,
        "parcel_count": len(parsed_parcels),
        "redline_overlap_m2": total_redline_overlap_m2,
        "raw_redline_overlap_m2": raw_total_redline_overlap_m2,
        "overlap_tolerance_m2": OVERLAP_TOLERANCE_M2,
        "checks": {
            "permanent_farmland": pf_check,
            "ecological_redline": eco_check,
            "urban_development_boundary": udb_check,
        },
        "landuse_compatibility": {
            "status": lu_status,
            "checked_parcels": len(parsed_parcels),
            "coded_parcels": coded_count,
            "conflict_count": len(hard_lu_conflicts),
            "warning_count": len(warn_lu_conflicts),
            "conflicts": conflicts,
            "catalog_codes": catalog_codes,
        },
        "parcels": [
            {
                "parcel_id": p["parcel_id"],
                "name": p["name"],
                "area_m2": p["area_m2"],
                "landuse_code": p["landuse"]["gb_code"],
                "landuse_label": p["landuse"]["label"],
                "catalog_key": p["landuse"]["catalog_key"],
            }
            for p in parsed_parcels
        ],
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "disclaimer": LEGAL_DISCLAIMER,
    }
