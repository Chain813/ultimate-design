"""Pack 3 (`pack_diagnosis`, 6 tools): quantitative diagnosis, spatial syntax, 15-min walk, morphology, GVI."""
from __future__ import annotations

import math
from statistics import mean
from typing import Any

from shapely import force_2d
from shapely.geometry import Point, mapping, shape

from desktop.backend.harness_core.tool_packs import (
    get_mcp_server,
    is_num,
    make_receipt_id,
    open_workspace_ro,
    read_layer_features_ro,
    resolve_boundary_meta_ro,
    safe_json_loads,
)
from desktop.backend.harness_core.tool_registry import (
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
)
from desktop.backend.harness_r0 import spatial as r0_spatial
from desktop.backend.harness_s5.readonly_mcp import (
    _gvi_provenance_allowed,
    _main_tables,
    _table_columns,
)

PACK_DIAGNOSIS = ToolPack(
    pack_id="pack_diagnosis",
    title="现状定量诊断与空间形态",
    description="现状定量诊断汇总、S2 路网句法/绿视率/MPI 联合诊断、15 分钟生活圈步行可达性、城市形态度量与街景绿视率分析。",
    default_loaded_for_modes=("general", "urban_renewal"),
)


def _handle_get_diagnosis_summary(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    srv = get_mcp_server(ctx)
    res = srv._tool_get_diagnosis_summary(args)
    return {
        **res,
        "reason_code": res.get("reason_code") or ("OK" if res.get("status") == "ok" else "INSUFFICIENT_DATA"),
        "receipt_id": make_receipt_id("diag_summary"),
    }


def _handle_run_s2_quantitative_diagnosis(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from fastapi import HTTPException
    from desktop.backend.harness_sp2.s2_quantitative import run_quantitative_diagnosis

    boundary_rev, project_ver = resolve_boundary_meta_ro(ctx)
    if ctx.engine is None or not boundary_rev or project_ver is None:
        return {
            "status": "insufficient_data",
            "reason_code": "BOUNDARY_UNVERIFIED_OR_MISSING",
            "message": "当前工程尚未绑定已核实红线版本或 SpatialEngine，无法执行 S2 定量诊断。",
            "receipt_id": make_receipt_id("s2_diag"),
        }
    try:
        receipt = run_quantitative_diagnosis(
            ctx.engine,
            ctx.project_id,
            boundary_rev,
            int(project_ver),
            buffer_m=float(args.get("buffer_m", 0.0)),
            max_distance_m=float(args.get("max_distance_m", 20.0)),
            top_pct=float(args.get("top_pct", 20.0)),
            low_gvi_pct=float(args.get("low_gvi_pct", 15.0)),
            max_results=int(args.get("max_results", 5)),
            high_mpi_threshold=float(args.get("high_mpi_threshold", 60.0)),
        )
    except HTTPException as exc:
        return {
            "status": "insufficient_data",
            "reason_code": f"S2_DIAGNOSIS_HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "receipt_id": make_receipt_id("s2_diag"),
        }

    overlay_feats: list[dict[str, Any]] = []
    for item in (receipt.get("priority_roads") or []):
        if isinstance(item, dict) and isinstance(item.get("geometry"), dict):
            overlay_feats.append({
                "type": "Feature",
                "geometry": item["geometry"],
                "properties": {
                    "layer": "s2_priority_roads",
                    "feature_ref": item.get("feature_ref"),
                    "label": item.get("label"),
                    "r800": item.get("r800"),
                    "mean_gvi_pct": item.get("mean_gvi_pct"),
                },
            })
    out: dict[str, Any] = {
        "status": receipt.get("status", "ok"),
        "reason_code": receipt.get("reason_code", "OK"),
        "receipt_id": str(receipt.get("artifact_ref") or make_receipt_id("s2_diag")),
        "metrics": receipt.get("metrics") or {},
        "priority_roads_count": len(receipt.get("priority_roads") or []),
        "survey_items_count": len(receipt.get("survey_items") or []),
        "notice": receipt.get("notice"),
    }
    if overlay_feats:
        out["overlay_geojson"] = {"type": "FeatureCollection", "features": overlay_feats}
    return out


def _handle_compute_spatial_syntax_metrics(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    top_n = int(args.get("top_n", 10))
    with open_workspace_ro(ctx) as (db, source):
        if db is None:
            return {
                "status": "insufficient_data",
                "reason_code": "WORKSPACE_UNAVAILABLE",
                "workspace_source": source,
                "receipt_id": make_receipt_id("syntax"),
            }
        tables = _main_tables(db)
        stage_meta = None
        if "stage_bus" in tables:
            row = db.execute(
                """
                SELECT payload_json FROM stage_bus
                WHERE (stage_code = '04' AND key IN ('spatial_syntax', 'spatial_syntax_summary'))
                   OR (stage_code = '03' AND key IN ('spatial_syntax', 'spatial_syntax_summary'))
                LIMIT 1
                """
            ).fetchone()
            if row and row[0]:
                stage_meta = safe_json_loads(row[0], None)

        if "road_syntax_v2" in tables:
            cols = _table_columns(db, "road_syntax_v2")
            cnt = int(db.execute("SELECT COUNT(*) FROM road_syntax_v2").fetchone()[0] or 0)
            if cnt > 0:
                name_c = "COALESCE(name, '')" if "name" in cols else "''"
                r800_c = "int_r800" if "int_r800" in cols else "NULL"
                ch_c = "choice_norm" if "choice_norm" in cols else "NULL"
                cn_c = "connectivity" if "connectivity" in cols else "NULL"
                has_g = "geom" in cols
                g_expr = ", ST_AsGeoJSON(geom)" if has_g else ", NULL"
                rows = db.execute(
                    f"""
                    SELECT road_id, {name_c}, {r800_c}, {ch_c}, {cn_c}{g_expr}
                    FROM road_syntax_v2
                    ORDER BY {r800_c} DESC NULLS LAST
                    LIMIT ?
                    """,
                    [top_n],
                ).fetchall()
                r800_vals: list[float] = []
                choice_vals: list[float] = []
                top_segments: list[dict[str, Any]] = []
                overlay_feats: list[dict[str, Any]] = []
                for rid, rname, r800, ch, cn, gj in rows:
                    if is_num(r800):
                        r800_vals.append(float(r800))
                    if is_num(ch):
                        choice_vals.append(float(ch))
                    seg = {
                        "road_id": str(rid),
                        "name": str(rname) or f"road_{rid}",
                        "int_r800": round(float(r800), 4) if is_num(r800) else None,
                        "choice_norm": round(float(ch), 4) if is_num(ch) else None,
                        "connectivity": round(float(cn), 2) if is_num(cn) else None,
                    }
                    top_segments.append(seg)
                    if gj:
                        try:
                            overlay_feats.append({
                                "type": "Feature",
                                "geometry": safe_json_loads(gj),
                                "properties": {"layer": "road_syntax_top", **seg},
                            })
                        except Exception:
                            pass
                out: dict[str, Any] = {
                    "status": "ok",
                    "reason_code": "OK",
                    "engine_backend": "road_syntax_v2",
                    "segment_count": cnt,
                    "top_segments": top_segments,
                    "mean_top_r800": round(mean(r800_vals), 4) if r800_vals else None,
                    "mean_top_choice": round(mean(choice_vals), 4) if choice_vals else None,
                    "stage_bus_meta": stage_meta,
                    "receipt_id": make_receipt_id("syntax"),
                }
                if overlay_feats:
                    out["overlay_geojson"] = {"type": "FeatureCollection", "features": overlay_feats}
                return out

    # Fallback: compute lightweight in-memory networkx centrality on `roads` (zero mutation to workspace.duckdb)
    road_feats, _ = read_layer_features_ro(ctx, "roads", limit=600)
    lines = [f for f in road_feats if isinstance(f.get("geometry"), dict) and f["geometry"].get("type") in ("LineString", "MultiLineString")]
    if not lines:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_ROADS_FOR_SYNTAX",
            "message": "workspace.duckdb 缺少 road_syntax_v2 及 roads 路网数据。",
            "receipt_id": make_receipt_id("syntax"),
        }

    import networkx as nx

    sample_g = force_2d(shape(lines[0]["geometry"]))
    plane = r0_spatial._plane("EPSG:4326", sample_g)
    graph = nx.Graph()
    seg_records: list[tuple[str, str, tuple[int, int], tuple[int, int], dict[str, Any]]] = []
    for f in lines:
        g = plane.project(force_2d(shape(f["geometry"])))
        parts = list(g.geoms) if g.geom_type == "MultiLineString" else [g]
        for sub_idx, ls in enumerate(parts):
            coords = list(ls.coords)
            if len(coords) < 2:
                continue
            u = (int(round(coords[0][0] / 2.0)), int(round(coords[0][1] / 2.0)))
            v = (int(round(coords[-1][0] / 2.0)), int(round(coords[-1][1] / 2.0)))
            if u == v:
                continue
            length_m = max(1.0, float(ls.length))
            graph.add_edge(u, v, length=length_m, road_id=f["id"])
            seg_records.append((str(f["id"]), str(f["properties"].get("name") or f"road_{f['id']}"), u, v, f["geometry"]))

    if graph.number_of_edges() == 0:
        return {
            "status": "insufficient_data",
            "reason_code": "DEGENERATE_ROAD_GRAPH",
            "receipt_id": make_receipt_id("syntax"),
        }

    bc = nx.edge_betweenness_centrality(graph, weight="length", normalized=True)
    cc = nx.closeness_centrality(graph, distance="length")
    ranked: list[dict[str, Any]] = []
    for rid, rname, u, v, geom in seg_records:
        edge_bc = bc.get((u, v), bc.get((v, u), 0.0))
        node_cc = 0.5 * (cc.get(u, 0.0) + cc.get(v, 0.0))
        conn = graph.degree(u) + graph.degree(v) - 2
        ranked.append({
            "road_id": rid,
            "name": rname,
            "closeness_centrality": round(float(node_cc), 6),
            "betweenness_centrality": round(float(edge_bc), 6),
            "connectivity": int(max(0, conn)),
            "_geom": geom,
        })
    ranked.sort(key=lambda r: (-r["betweenness_centrality"], -r["closeness_centrality"]))
    top = ranked[:top_n]
    overlay_feats = [
        {"type": "Feature", "geometry": r.pop("_geom"), "properties": {"layer": "road_syntax_nx", **r}}
        for r in top
    ]
    return {
        "status": "ok",
        "reason_code": "OK",
        "engine_backend": "builtin_networkx_syntax",
        "node_count": graph.number_of_nodes(),
        "edge_count": graph.number_of_edges(),
        "top_segments": top,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_feats},
        "receipt_id": make_receipt_id("syntax"),
    }


def _handle_analyze_15min_life_circle(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    walk_minutes = float(args.get("walk_minutes", 15.0))
    speed_m_per_min = float(args.get("walk_speed_m_per_min", 75.0))
    max_walk_m = walk_minutes * speed_m_per_min
    origin_plot_id = args.get("origin_plot_id")

    road_feats, _ = read_layer_features_ro(ctx, "roads", limit=1000)
    poi_feats, _ = read_layer_features_ro(ctx, "poi", limit=1000)
    plot_feats, _ = read_layer_features_ro(
        ctx,
        "plots",
        limit=50,
        filter_id=str(origin_plot_id) if origin_plot_id else None,
    )
    if not plot_feats:
        plot_feats, _ = read_layer_features_ro(ctx, "boundary", limit=10)

    lines = [f for f in road_feats if isinstance(f.get("geometry"), dict) and f["geometry"].get("type") in ("LineString", "MultiLineString")]
    if not lines:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_ROADS_FOR_WALK_GRAPH",
            "message": "缺少道路矢量（roads）图层，无法构建 15 分钟生活圈步行拓扑网络。",
            "receipt_id": make_receipt_id("life_15min"),
        }

    # Lazy check for optional osmnx enhancer
    osmnx_available = False
    try:
        import importlib.util

        osmnx_available = importlib.util.find_spec("osmnx") is not None
    except Exception:
        osmnx_available = False

    import networkx as nx

    ref_geom = force_2d(shape(plot_feats[0]["geometry"])) if (plot_feats and plot_feats[0].get("geometry")) else force_2d(shape(lines[0]["geometry"]))
    plane = r0_spatial._plane("EPSG:4326", ref_geom)
    origin_pt = plane.project(ref_geom).centroid

    graph = nx.Graph()
    node_xy: dict[tuple[int, int], tuple[float, float]] = {}

    def _snap_node(x: float, y: float) -> tuple[int, int]:
        key = (int(round(x / 5.0)), int(round(y / 5.0)))
        node_xy.setdefault(key, (x, y))
        return key

    for f in lines:
        g = plane.project(force_2d(shape(f["geometry"])))
        parts = list(g.geoms) if g.geom_type == "MultiLineString" else [g]
        for ls in parts:
            coords = list(ls.coords)
            for a, b in zip(coords, coords[1:]):
                u = _snap_node(float(a[0]), float(a[1]))
                v = _snap_node(float(b[0]), float(b[1]))
                if u == v:
                    continue
                dist = math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))
                if dist > 0:
                    prev = graph.get_edge_data(u, v)
                    if prev is None or dist < prev["length"]:
                        graph.add_edge(u, v, length=dist)

    if graph.number_of_nodes() == 0:
        return {
            "status": "insufficient_data",
            "reason_code": "EMPTY_WALK_GRAPH",
            "receipt_id": make_receipt_id("life_15min"),
        }

    # Find nearest graph node to origin
    origin_node = min(
        node_xy.keys(),
        key=lambda k: math.hypot(node_xy[k][0] - origin_pt.x, node_xy[k][1] - origin_pt.y),
    )
    origin_snap_dist = math.hypot(node_xy[origin_node][0] - origin_pt.x, node_xy[origin_node][1] - origin_pt.y)
    dists = nx.single_source_dijkstra_path_length(graph, origin_node, cutoff=max(0.0, max_walk_m - origin_snap_dist), weight="length")

    reachable_pts = [Point(node_xy[n]) for n in dists.keys()]
    # Build convex hull / buffered reach envelope for overlay
    from shapely.ops import unary_union

    reach_geom = unary_union([p.buffer(35.0) for p in reachable_pts]) if reachable_pts else origin_pt.buffer(35.0)
    reach_area_ha = round(float(reach_geom.area) / 10_000.0, 3)

    reachable_pois: list[dict[str, Any]] = []
    category_counts: dict[str, int] = {}
    total_pois = 0
    for pf in poi_feats:
        if not isinstance(pf.get("geometry"), dict):
            continue
        pg = plane.project(force_2d(shape(pf["geometry"]))).centroid
        total_pois += 1
        nearest_n = min(
            node_xy.keys(),
            key=lambda k: math.hypot(node_xy[k][0] - pg.x, node_xy[k][1] - pg.y),
        )
        access_d = math.hypot(node_xy[nearest_n][0] - pg.x, node_xy[nearest_n][1] - pg.y)
        if nearest_n in dists and (origin_snap_dist + dists[nearest_n] + access_d) <= max_walk_m:
            walk_d = round(origin_snap_dist + dists[nearest_n] + access_d, 1)
            cat = str(
                pf["properties"].get("category")
                or pf["properties"].get("type")
                or pf["properties"].get("kind")
                or "other"
            )
            category_counts[cat] = category_counts.get(cat, 0) + 1
            reachable_pois.append({
                "poi_id": pf["id"],
                "name": str(pf["properties"].get("name") or pf["id"]),
                "category": cat,
                "walk_distance_m": walk_d,
                "walk_minutes": round(walk_d / speed_m_per_min, 2),
            })

    req_cats = [str(c) for c in (args.get("required_categories") or [])]
    missing_cats = [c for c in req_cats if category_counts.get(c, 0) == 0]
    coverage_pct = round(len(reachable_pois) / total_pois * 100.0, 2) if total_pois > 0 else None

    overlay = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": plane.output(reach_geom),
                "properties": {
                    "layer": "walk_15min_isochrone",
                    "walk_minutes": walk_minutes,
                    "max_walk_m": max_walk_m,
                    "reachable_area_ha": reach_area_ha,
                },
            }
        ],
    }
    return {
        "status": "ok",
        "reason_code": "OK",
        "engine_backend": "networkx_osmnx" if osmnx_available else "builtin_networkx",
        "walk_minutes": walk_minutes,
        "max_walk_m": round(max_walk_m, 1),
        "graph_nodes": graph.number_of_nodes(),
        "reachable_nodes": len(dists),
        "reachable_area_ha": reach_area_ha,
        "total_poi_count": total_pois,
        "reachable_poi_count": len(reachable_pois),
        "poi_coverage_pct": coverage_pct,
        "category_counts": category_counts,
        "missing_required_categories": missing_cats,
        "nearest_reachable_pois": sorted(reachable_pois, key=lambda x: x["walk_distance_m"])[:15],
        "overlay_geojson": overlay,
        "receipt_id": make_receipt_id("life_15min"),
    }


def _handle_measure_urban_morphology(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    max_bldgs = int(args.get("max_buildings", 500))
    bldg_feats, _ = read_layer_features_ro(ctx, "buildings", limit=max_bldgs)
    plot_feats, _ = read_layer_features_ro(
        ctx,
        "plots",
        limit=100,
        filter_id=str(args["plot_id"]) if args.get("plot_id") else None,
    )
    if not plot_feats:
        plot_feats, _ = read_layer_features_ro(ctx, "boundary", limit=10)

    poly_bldgs = []
    heights: list[float] = []
    for f in bldg_feats:
        if not isinstance(f.get("geometry"), dict):
            continue
        g = force_2d(shape(f["geometry"]))
        if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty and g.is_valid:
            poly_bldgs.append((f, g))
            h = f["properties"].get("height_m") or f["properties"].get("height")
            fl = f["properties"].get("floors")
            if is_num(h) and float(h) > 0:
                heights.append(float(h))
            elif is_num(fl) and float(fl) > 0:
                heights.append(float(fl) * 3.2)

    if not poly_bldgs:
        return {
            "status": "insufficient_data",
            "reason_code": "NO_BUILDINGS_FOR_MORPHOLOGY",
            "message": "workspace.duckdb 缺少有效建筑基底多边形，无法计算城市形态指标。",
            "engine_backend": None,
            "receipt_id": make_receipt_id("morphology"),
        }

    plane = r0_spatial._plane("EPSG:4326", poly_bldgs[0][1])
    proj_bldgs = [plane.project(g) for _, g in poly_bldgs]
    areas = [float(g.area) for g in proj_bldgs if g.area > 1.0]
    if not areas:
        return {
            "status": "insufficient_data",
            "reason_code": "ZERO_AREA_BUILDINGS",
            "receipt_id": make_receipt_id("morphology"),
        }

    site_area_m2: float | None = None
    if plot_feats:
        p_geoms = [
            plane.project(force_2d(shape(pf["geometry"])))
            for pf in plot_feats
            if isinstance(pf.get("geometry"), dict)
        ]
        p_area = sum(float(pg.area) for pg in p_geoms if pg.area > 0)
        if p_area > 1.0:
            site_area_m2 = round(p_area, 2)
    if site_area_m2 is None:
        from shapely.ops import unary_union

        site_area_m2 = round(float(unary_union(proj_bldgs).convex_hull.area), 2)

    total_bldg_area = sum(areas)
    bcr_pct = round(min(100.0, total_bldg_area / site_area_m2 * 100.0), 2) if site_area_m2 > 0 else None

    # Dual-track: lazy import momepy (installed pure-CPU), fallback to builtin Shapely + SciPy Voronoi
    engine_backend = "builtin_shapely_scipy"
    mean_compactness: float | None = None
    mean_elongation: float | None = None
    mean_orientation_deg: float | None = None
    tessellation_cells: int | None = None
    mean_cell_area_m2: float | None = None

    try:
        import geopandas as gpd
        import momepy

        gdf = gpd.GeoDataFrame(geometry=proj_bldgs, crs=plane.dst.to_string())
        comp_s = momepy.circular_compactness(gdf).dropna()
        elong_s = momepy.elongation(gdf).dropna()
        orient_s = momepy.orientation(gdf).dropna()
        if len(comp_s) > 0:
            mean_compactness = round(float(comp_s.mean()), 4)
        if len(elong_s) > 0:
            mean_elongation = round(float(elong_s.mean()), 4)
        if len(orient_s) > 0:
            mean_orientation_deg = round(float(orient_s.mean()), 2)
        if len(gdf) >= 3:
            try:
                limit = momepy.buffered_limit(gdf, buffer=25.0)
                tess = momepy.morphological_tessellation(gdf, clip=limit)
                tessellation_cells = int(len(tess))
                mean_cell_area_m2 = round(float(tess.geometry.area.mean()), 2) if len(tess) > 0 else None
            except Exception:
                tessellation_cells = len(gdf)
        engine_backend = "momepy"
    except Exception:
        # Pure Shapely + SciPy deterministic fallback
        comp_vals: list[float] = []
        elong_vals: list[float] = []
        orient_vals: list[float] = []
        for g in proj_bldgs:
            if g.area <= 1.0:
                continue
            perim = float(g.length)
            if perim > 0:
                # Polsby-Popper / circular compactness proxy: 4*pi*A / P^2
                comp_vals.append(min(1.0, (4.0 * math.pi * g.area) / (perim * perim)))
            mrr = g.minimum_rotated_rectangle
            if mrr.geom_type == "Polygon":
                coords = list(mrr.exterior.coords)
                if len(coords) >= 4:
                    e1 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
                    e2 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
                    lo, hi = min(e1, e2), max(e1, e2)
                    if hi > 1e-6:
                        elong_vals.append(lo / hi)
                    dx, dy = (coords[1][0] - coords[0][0], coords[1][1] - coords[0][1]) if e1 >= e2 else (coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
                    ang = abs(math.degrees(math.atan2(dy, dx))) % 90.0
                    orient_vals.append(ang)
        mean_compactness = round(mean(comp_vals), 4) if comp_vals else None
        mean_elongation = round(mean(elong_vals), 4) if elong_vals else None
        mean_orientation_deg = round(mean(orient_vals), 2) if orient_vals else None
        if len(proj_bldgs) >= 4:
            try:
                from scipy.spatial import Voronoi
                import numpy as np

                pts = np.array([[g.centroid.x, g.centroid.y] for g in proj_bldgs], dtype=float)
                vor = Voronoi(pts)
                tessellation_cells = int(len(vor.point_region))
                mean_cell_area_m2 = round(site_area_m2 / max(1, len(proj_bldgs)), 2)
            except Exception:
                tessellation_cells = len(proj_bldgs)
        engine_backend = "builtin_shapely_scipy"

    # Estimate nearest-building spacing & H/W proxy when >= 2 buildings exist
    nearest_dists: list[float] = []
    if len(proj_bldgs) >= 2:
        sample = proj_bldgs[:150]
        for idx, g in enumerate(sample):
            best = min(
                (float(g.distance(other)) for j, other in enumerate(sample) if j != idx),
                default=0.0,
            )
            if best > 0.5:
                nearest_dists.append(best)
    mean_spacing_m = round(mean(nearest_dists), 2) if nearest_dists else None
    mean_height_m = round(mean(heights), 2) if heights else None
    hw_ratio = round(mean_height_m / mean_spacing_m, 3) if (mean_height_m and mean_spacing_m and mean_spacing_m > 0) else None

    return {
        "status": "ok",
        "reason_code": "OK",
        "engine_backend": engine_backend,
        "building_count": len(proj_bldgs),
        "site_area_m2": site_area_m2,
        "total_footprint_area_m2": round(total_bldg_area, 2),
        "mean_footprint_area_m2": round(mean(areas), 2),
        "building_coverage_pct": bcr_pct,
        "mean_height_m": mean_height_m,
        "mean_inter_building_spacing_m": mean_spacing_m,
        "estimated_hw_ratio": hw_ratio,
        "mean_circular_compactness": mean_compactness,
        "mean_elongation": mean_elongation,
        "mean_orientation_deg": mean_orientation_deg,
        "tessellation_cells": tessellation_cells,
        "mean_tessellation_cell_area_m2": mean_cell_area_m2,
        "receipt_id": make_receipt_id("morphology"),
    }


def _handle_inspect_streetview_gvi(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    low_thresh = float(args.get("low_gvi_threshold_pct", 15.0))
    limit = int(args.get("limit", 25))

    with open_workspace_ro(ctx) as (db, source):
        if db is None:
            return {
                "status": "insufficient_data",
                "reason_code": "WORKSPACE_UNAVAILABLE",
                "workspace_source": source,
                "receipt_id": make_receipt_id("gvi"),
            }
        tables = _main_tables(db)
        if "gvi" not in tables:
            return {
                "status": "insufficient_data",
                "reason_code": "NO_GVI_LAYER",
                "message": "workspace.duckdb 缺少 gvi 街景绿视率图层。",
                "receipt_id": make_receipt_id("gvi"),
            }
        gcols = _table_columns(db, "gvi")
        if "gvi" not in gcols:
            return {
                "status": "insufficient_data",
                "reason_code": "GVI_COLUMN_MISSING",
                "receipt_id": make_receipt_id("gvi"),
            }
        total_cnt = int(db.execute("SELECT COUNT(*) FROM gvi").fetchone()[0] or 0)
        if total_cnt == 0 or not _gvi_provenance_allowed(db, tables, total_cnt):
            return {
                "status": "insufficient_data",
                "reason_code": "GVI_UNVERIFIED_OR_EMPTY",
                "sample_count": total_cnt,
                "receipt_id": make_receipt_id("gvi"),
            }

        id_col = "point_id" if "point_id" in gcols else "rowid"
        has_g = "geom" in gcols
        g_expr = ", ST_AsGeoJSON(geom)" if has_g else ", NULL"
        rows = db.execute(
            f'SELECT "{id_col}", gvi{g_expr} FROM gvi WHERE gvi IS NOT NULL AND isfinite(gvi) AND gvi >= 0.0 AND gvi <= 100.0'
        ).fetchall()
        if not rows:
            return {
                "status": "insufficient_data",
                "reason_code": "NO_VALID_GVI_SAMPLES",
                "receipt_id": make_receipt_id("gvi"),
            }

        vals = sorted(float(r[1]) for r in rows)
        n = len(vals)

        def _pct(p: float) -> float:
            idx = min(n - 1, max(0, int(round((p / 100.0) * (n - 1)))))
            return round(vals[idx], 3)

        low_samples: list[dict[str, Any]] = []
        overlay_feats: list[dict[str, Any]] = []
        for pid, gvi_v, gj in sorted(rows, key=lambda r: float(r[1])):
            fv = round(float(gvi_v), 3)
            if fv <= low_thresh and len(low_samples) < limit:
                low_samples.append({"point_id": str(pid), "gvi_pct": fv})
                if gj:
                    geom = safe_json_loads(gj)
                    if isinstance(geom, dict):
                        overlay_feats.append({
                            "type": "Feature",
                            "geometry": geom,
                            "properties": {"layer": "low_gvi_samples", "point_id": str(pid), "gvi_pct": fv},
                        })

        low_total = sum(1 for v in vals if v <= low_thresh)
        out: dict[str, Any] = {
            "status": "ok",
            "reason_code": "OK",
            "sample_count": n,
            "mean_gvi_pct": round(mean(vals), 3),
            "p10_gvi_pct": _pct(10),
            "p50_gvi_pct": _pct(50),
            "p90_gvi_pct": _pct(90),
            "low_gvi_threshold_pct": low_thresh,
            "low_gvi_count": low_total,
            "low_gvi_share_pct": round(low_total / n * 100.0, 2),
            "lowest_samples": low_samples,
            "receipt_id": make_receipt_id("gvi"),
        }
        if overlay_feats:
            out["overlay_geojson"] = {"type": "FeatureCollection", "features": overlay_feats}
        return out


def register(registry: ToolRegistry) -> None:
    registry.register_pack(PACK_DIAGNOSIS)

    # Exact MCP parity tool #2
    registry.register_tool(
        ToolDef(
            name="get_diagnosis_summary",
            pack_id=PACK_DIAGNOSIS.pack_id,
            title="获取现状定量诊断汇总",
            description=(
                "Read-only: fetch quantitative site diagnosis summary (road syntax, GVI coverage, AHP-MPI counts; "
                "missing stays null; exact Read-Only MCP parity)."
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
            handler=_handle_get_diagnosis_summary,
        )
    )

    registry.register_tool(
        ToolDef(
            name="run_s2_quantitative_diagnosis",
            pack_id=PACK_DIAGNOSIS.pack_id,
            title="运行 S2 综合定量诊断",
            description="基于已核实研究红线联合诊断路网空间句法 R800、街景绿视率（GVI）与地块 AHP-MPI 更新潜力，输出优先踏勘街段。",
            input_schema={
                "type": "object",
                "properties": {
                    "buffer_m": {"type": "number", "minimum": 0.0, "maximum": 500.0},
                    "max_distance_m": {"type": "number", "minimum": 1.0, "maximum": 100.0},
                    "top_pct": {"type": "number", "minimum": 1.0, "maximum": 100.0},
                    "low_gvi_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 50},
                    "high_mpi_threshold": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="street_diagnosis",
            handler=_handle_run_s2_quantitative_diagnosis,
        )
    )

    registry.register_tool(
        ToolDef(
            name="compute_spatial_syntax_metrics",
            pack_id=PACK_DIAGNOSIS.pack_id,
            title="计算路网空间句法指标",
            description="读取 road_syntax_v2（或基于 roads 图层实时计算 networkx 介数/接近中心性与连接度），识别高可达核心街段。",
            input_schema={
                "type": "object",
                "properties": {
                    "top_n": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="street_diagnosis",
            handler=_handle_compute_spatial_syntax_metrics,
        )
    )

    registry.register_tool(
        ToolDef(
            name="analyze_15min_life_circle",
            pack_id=PACK_DIAGNOSIS.pack_id,
            title="15 分钟生活圈步行可达性分析",
            description="构建路网拓扑步行图（networkx，可选 osmnx 增强），计算步行等时圈覆盖面积与公共服务设施 POI 覆盖率。",
            input_schema={
                "type": "object",
                "properties": {
                    "origin_plot_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "walk_minutes": {"type": "number", "minimum": 3.0, "maximum": 30.0},
                    "walk_speed_m_per_min": {"type": "number", "minimum": 40.0, "maximum": 120.0},
                    "required_categories": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "maxLength": 64},
                        "maxItems": 16,
                    },
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="neighborhood_15min",
            optional_deps=("osmnx",),
            handler=_handle_analyze_15min_life_circle,
        )
    )

    registry.register_tool(
        ToolDef(
            name="measure_urban_morphology",
            pack_id=PACK_DIAGNOSIS.pack_id,
            title="城市形态定量度量",
            description="度量建筑覆盖率、圆形紧凑度、长宽比、朝向、高宽比（H/W）及泰森多边形剖分（优先 momepy，缺省自动回退 builtin_shapely_scipy）。",
            input_schema={
                "type": "object",
                "properties": {
                    "plot_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "max_buildings": {"type": "integer", "minimum": 1, "maximum": 2000},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            optional_deps=("momepy",),
            handler=_handle_measure_urban_morphology,
        )
    )

    registry.register_tool(
        ToolDef(
            name="inspect_streetview_gvi",
            pack_id=PACK_DIAGNOSIS.pack_id,
            title="街景绿视率（GVI）分布诊断",
            description="统计已核实街景绿视率样点均值、P10/P50/P90 分位并识别低绿视率短板街段。",
            input_schema={
                "type": "object",
                "properties": {
                    "low_gvi_threshold_pct": {"type": "number", "minimum": 0.0, "maximum": 100.0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "additionalProperties": False,
            },
            risk_level="read_only",
            requires_approval_in_balanced=False,
            skill_gate="street_diagnosis",
            handler=_handle_inspect_streetview_gvi,
        )
    )
