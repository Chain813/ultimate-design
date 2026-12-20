"""Read-only real-project draft extraction and explicit human-verification compilers for R0 and R1.

Never mutates workspace.duckdb and NEVER upgrades unverified basemap features into verified
evidence automatically. Every extracted object starts as unverified/unknown/disallowed until
the human explicitly confirms it with traceable source metadata.
"""
from __future__ import annotations

from contextlib import closing
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from fastapi import HTTPException
from shapely import force_2d, from_geojson, union_all
from shapely.errors import ShapelyError
from shapely.geometry import LineString, MultiLineString, Point, Polygon, mapping, shape
from shapely.ops import unary_union

from desktop.backend.boundary_export import _decode, _snapshot
from desktop.backend.harness_r0.scope import MAX_PROJECT_FEATURES, MAX_RAW_BYTES, _id
from desktop.backend.harness_r0.spatial import TOLERANCE_M, _plane, is_open_at
from .spatial_ops import screen_layer_crs_sanity
from .store import WorkingAnchorStore

_MAX_DRAFT_ROADS = 250
_MAX_DRAFT_BUILDINGS = 200
_MAX_DRAFT_PLOTS = 80
_MAX_DRAFT_POIS = 120
_REF_SAFE = re.compile(r"^[A-Za-z0-9_-]{2,60}$")


def _clean_ref(prefix: str, raw_id: Any, index: int) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", str(raw_id or index)).strip("_")
    base = f"{prefix}_{slug or index}"
    if len(base) > 56:
        base = f"{prefix}_{sha256(base.encode('utf-8')).hexdigest()[:16]}"
    return base


def _table_columns(db, table_name: str) -> set[str]:
    rows = db.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ?
        """,
        [table_name],
    ).fetchall()
    return {str(r[0]) for r in rows}


def _extract_road_graph(road_geoms: list[tuple[Any, Any, str]], boundary_geom, plane) -> tuple[list[dict], list[dict]]:
    """Convert road LineStrings clipped inside boundary into a clean deduplicated node/edge draft graph."""
    boundary_p = plane.project(boundary_geom)
    # Quantize projected coordinates to 0.5m grid so shared intersections stitch cleanly in draft preview.
    node_keys: dict[tuple[int, int], str] = {}
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def get_or_add_node(pt_p: Point) -> str:
        key = (round(pt_p.x * 2), round(pt_p.y * 2))
        if key in node_keys:
            return node_keys[key]
        idx = len(nodes) + 1
        ref = f"rn_{idx:03d}"
        node_keys[key] = ref
        nodes.append({
            "node_ref": ref,
            "level": 0,
            "geometry": plane.output(pt_p),
            "_proj": pt_p,
        })
        return ref

    def iter_lines(geom):
        if geom.is_empty:
            return
        if isinstance(geom, LineString):
            yield geom
        elif isinstance(geom, MultiLineString):
            for sub in geom.geoms:
                if not sub.is_empty:
                    yield sub
        elif hasattr(geom, "geoms"):
            for sub in geom.geoms:
                yield from iter_lines(sub)

    for idx, (road_id, raw_geom, road_name) in enumerate(road_geoms):
        if len(edges) >= _MAX_DRAFT_ROADS:
            break
        try:
            proj = plane.project(raw_geom)
        except Exception:
            continue
        clipped = proj.intersection(boundary_p)
        for seg in iter_lines(clipped):
            if seg.length < 1.5 or not seg.is_simple:
                continue
            coords = list(seg.coords)
            if len(coords) < 2:
                continue
            p_start = Point(coords[0])
            p_end = Point(coords[-1])
            if not (boundary_p.covers(p_start) or boundary_p.buffer(0.05).covers(p_start)):
                continue
            if not (boundary_p.covers(p_end) or boundary_p.buffer(0.05).covers(p_end)):
                continue
            a = get_or_add_node(p_start)
            b = get_or_add_node(p_end)
            if a == b:
                continue
            pair = (min(a, b), max(a, b))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            na = next(n["_proj"] for n in nodes if n["node_ref"] == a)
            nb = next(n["_proj"] for n in nodes if n["node_ref"] == b)
            mid_coords = coords[1:-1]
            exact_line = LineString([(na.x, na.y), *mid_coords, (nb.x, nb.y)])
            if not exact_line.is_valid or not exact_line.is_simple or exact_line.length <= TOLERANCE_M:
                exact_line = LineString([(na.x, na.y), (nb.x, nb.y)])
            if not (boundary_p.covers(exact_line) or boundary_p.buffer(0.1).covers(exact_line)):
                continue
            edge_ref = _clean_ref("re", f"{road_id}_{len(edges) + 1}", len(edges) + 1)
            edges.append({
                "edge_ref": edge_ref,
                "from_ref": a,
                "to_ref": b,
                "level": 0,
                "bidirectional": True,
                "access_status": "unknown",
                "open_conditions": None,
                "allowed_groups": ["pedestrian"],
                "stitched": False,
                "inferred": False,
                "length_m": round(float(exact_line.length), 2),
                "label": str(road_name or f"路段 {len(edges) + 1}")[:60],
                "geometry": plane.output(exact_line),
                "review_status": "unverified",
                "source_layer": "roads",
            })

    return nodes, edges


def _nearest_node(pt_p: Point, nodes: list[dict[str, Any]], *, max_dist_m: float = 500.0) -> tuple[str | None, float]:
    best_ref = None
    best_d = max_dist_m + 1.0
    for n in nodes:
        d = float(pt_p.distance(n["_proj"]))
        if d < best_d:
            best_d = d
            best_ref = n["node_ref"]
    if best_ref is None or best_d > max_dist_m:
        return None, math.inf
    return best_ref, best_d


import math  # noqa: E402


def _safe_interior_point(poly_p: Polygon, boundary_p: Polygon) -> Point | None:
    inside = poly_p.intersection(boundary_p)
    if inside.is_empty:
        return None
    pt = inside.representative_point()
    if boundary_p.covers(pt) and poly_p.covers(pt):
        return pt
    return None


def extract_project_draft(
    engine,
    project_id: str,
    boundary_revision: str,
    project_version: int,
    folder: Path | str,
) -> dict[str, Any]:
    """Read-only extraction of unverified R0 and R1 survey drafts from active project layers + working anchors."""
    from src.config.paths import GIS_DIR

    rows = _snapshot(engine, project_id, boundary_revision)
    if len(rows) > MAX_PROJECT_FEATURES or sum(len(wkb) for _, _, wkb in rows) > MAX_RAW_BYTES:
        raise HTTPException(413, "研究红线复杂度超出草案抽取限额。")

    with closing(engine._connections[project_id].cursor()) as db:
        entry = db.execute(
            "SELECT payload_json FROM main.stage_bus WHERE stage_code='00' AND key='layer_source_boundary'"
        ).fetchone()
        provenance = json.loads(entry[0]) if entry else {}
        if (not isinstance(provenance, dict)
                or provenance.get("origin") != "explicit_import"
                or provenance.get("revision") != boundary_revision
                or provenance.get("count") != len(rows)):
            raise HTTPException(409, "无法核实当前研究红线来源，请先在底图导入或手绘保存红线。")

        area = union_all([force_2d(x) for x in _decode(rows)])
        demo_path = GIS_DIR / "Boundary_Scope.geojson"
        if demo_path.is_file():
            demo = force_2d(from_geojson(demo_path.read_bytes()))
            if area.equals(demo):
                raise HTTPException(409, "当前范围为示范红线，请导入或手绘本项目研究红线后再提取草案。")
        if area.is_empty or not area.is_valid:
            raise HTTPException(422, "研究红线几何无效，无法提取草案。")

        boundary_geojson = mapping(area)
        plane = _plane("EPSG:4326", area)
        boundary_p = plane.project(area)

        buildings_out: list[dict[str, Any]] = []
        raw_building_geoms: list[tuple[str, Any, bool, str]] = []
        if engine._table_exists(db, "buildings"):
            cols = _table_columns(db, "buildings")
            hist_expr = "COALESCE(is_historical, FALSE)" if "is_historical" in cols else "FALSE"
            name_expr = "COALESCE(hist_name, '')" if "hist_name" in cols else "''"
            b_rows = db.execute(
                f"""
                SELECT bldg_id, {hist_expr}, {name_expr}, ST_AsGeoJSON(geom)
                FROM main.buildings
                WHERE geom IS NOT NULL AND ST_IsValid(geom)
                  AND ST_Intersects(geom, ST_GeomFromText(?)) AND ST_Dimension(geom) = 2
                ORDER BY bldg_id LIMIT ?
                """,
                [area.wkt, _MAX_DRAFT_BUILDINGS],
            ).fetchall()
            for bid, is_hist, hname, raw_g in b_rows:
                try:
                    g = force_2d(shape(json.loads(raw_g)))
                except (ValueError, ShapelyError):
                    continue
                if g.is_empty or not g.is_valid:
                    continue
                ref = _id("building", project_id, bid, g.normalize().wkb_hex)
                crosses = not area.covers(g)
                gp = plane.project(g)
                raw_building_geoms.append((ref, g, bool(is_hist) or crosses, str(hname or "")))
                buildings_out.append({
                    "feature_ref": ref,
                    "source_bldg_id": str(bid),
                    "kind": "building",
                    "label": str(hname).strip() or f"建筑 {bid}",
                    "area_m2": round(float(gp.area), 2),
                    "crosses_boundary": crosses,
                    "is_historical_hint": bool(is_hist),
                    "locked": crosses,
                    "verified": False,
                    "protection_status": "unknown",
                    "review_status": "unverified",
                    "source_layer": "buildings",
                    "geometry": mapping(g),
                })

        road_rows_geom: list[tuple[Any, Any, str]] = []
        if engine._table_exists(db, "roads"):
            cols = _table_columns(db, "roads")
            name_expr = "COALESCE(name, '')" if "name" in cols else "''"
            id_expr = "road_id" if "road_id" in cols else "row_number() OVER ()"
            r_rows = db.execute(
                f"""
                SELECT {id_expr}, {name_expr}, ST_AsGeoJSON(geom)
                FROM main.roads
                WHERE geom IS NOT NULL AND ST_IsValid(geom)
                  AND ST_Intersects(geom, ST_GeomFromText(?))
                LIMIT ?
                """,
                [area.wkt, _MAX_DRAFT_ROADS * 2],
            ).fetchall()
            for rid, rname, raw_g in r_rows:
                try:
                    g = force_2d(shape(json.loads(raw_g)))
                except (ValueError, ShapelyError):
                    continue
                if not g.is_empty and g.is_valid:
                    road_rows_geom.append((rid, g, str(rname or "")))

        plots_raw: list[tuple[str, str, Any]] = []
        if engine._table_exists(db, "plots"):
            cols = _table_columns(db, "plots")
            name_expr = "COALESCE(name, '')" if "name" in cols else "''"
            p_rows = db.execute(
                f"""
                SELECT plot_id, {name_expr}, ST_AsGeoJSON(geom)
                FROM main.plots
                WHERE geom IS NOT NULL AND ST_IsValid(geom)
                  AND ST_Intersects(geom, ST_GeomFromText(?)) AND ST_Dimension(geom) = 2
                ORDER BY plot_id LIMIT ?
                """,
                [area.wkt, _MAX_DRAFT_PLOTS],
            ).fetchall()
            for pid_val, pname, raw_g in p_rows:
                try:
                    g = force_2d(shape(json.loads(raw_g)))
                except (ValueError, ShapelyError):
                    continue
                if not g.is_empty and g.is_valid:
                    plots_raw.append((str(pid_val), str(pname or f"地块 {pid_val}"), g))

        pois_raw: list[tuple[str, str, str, Any]] = []
        if engine._table_exists(db, "poi"):
            cols = _table_columns(db, "poi")
            name_expr = "COALESCE(name, '')" if "name" in cols else "''"
            cat_expr = "COALESCE(category, '')" if "category" in cols else "''"
            poi_rows = db.execute(
                f"""
                SELECT poi_id, {name_expr}, {cat_expr}, ST_AsGeoJSON(geom)
                FROM main.poi
                WHERE geom IS NOT NULL AND ST_IsValid(geom)
                  AND ST_Intersects(geom, ST_GeomFromText(?))
                ORDER BY poi_id LIMIT ?
                """,
                [area.wkt, _MAX_DRAFT_POIS],
            ).fetchall()
            for poi_id, pname, pcat, raw_g in poi_rows:
                try:
                    g = force_2d(shape(json.loads(raw_g)))
                except (ValueError, ShapelyError):
                    continue
                if not g.is_empty and g.is_valid and g.geom_type == "Point":
                    pois_raw.append((str(poi_id), str(pname or f"设施 {poi_id}"), str(pcat or "facility"), g))

        layer_counts = {}
        for tbl in ("buildings", "roads", "plots", "poi", "landuse", "gvi"):
            if engine._table_exists(db, tbl):
                layer_counts[tbl] = int(db.execute(f"SELECT count(*) FROM main.{tbl}").fetchone()[0])
            else:
                layer_counts[tbl] = 0

    # Merge saved working anchors from isolated harness-proposals.duckdb
    anchor_items = WorkingAnchorStore(folder, project_id).list()["items"]

    # Build draft road graph
    nodes_internal, edges_out = _extract_road_graph(road_rows_geom, area, plane)
    nodes_out = [{"node_ref": n["node_ref"], "level": n["level"], "geometry": n["geometry"]} for n in nodes_internal]

    # Collect locked polygons (historical buildings + user-drawn 'locked' working anchors)
    locked_geoms: list[dict[str, Any]] = []
    locked_proj = []
    for ref, g, is_locked_hint, _ in raw_building_geoms:
        if is_locked_hint and area.covers(g):
            locked_geoms.append(mapping(g))
            locked_proj.append(plane.project(g))
    for anc in anchor_items:
        if anc["kind"] == "locked":
            ag = shape(anc["geometry"])
            if ag.is_valid and not ag.is_empty:
                locked_geoms.append(anc["geometry"])
                locked_proj.append(plane.project(ag))
    locked_union = unary_union(locked_proj) if locked_proj else None

    # Build R0 working anchors list (from user-drawn gates/courtyards/corridors + candidate road-end gates)
    r0_anchors: list[dict[str, Any]] = []
    seen_anchor_refs: set[str] = set()
    for anc in anchor_items:
        if anc["kind"] in ("gate", "courtyard", "corridor"):
            g = shape(anc["geometry"])
            if not area.covers(g):
                continue
            ref = _clean_ref(anc["kind"], anc["anchor_id"], len(r0_anchors) + 1)
            if ref in seen_anchor_refs:
                continue
            seen_anchor_refs.add(ref)
            props = anc.get("properties") or {}
            r0_anchors.append({
                "feature_ref": ref,
                "anchor_id": anc["anchor_id"],
                "kind": anc["kind"],
                "label": anc["label"],
                "verified": False,
                "access": props.get("access") if props.get("access") in ("open", "closed") else "unknown",
                "open_conditions": props.get("open_conditions"),
                "review_status": "unverified",
                "source_layer": "working_anchors",
                "geometry": anc["geometry"],
            })

    # If user hasn't drawn gates yet, suggest up to 4 candidate gate points from road network endpoints
    if not any(a["kind"] == "gate" for a in r0_anchors) and nodes_internal:
        for idx, n in enumerate(nodes_internal[:4]):
            ref = f"gate_cand_{idx + 1:02d}"
            if ref not in seen_anchor_refs:
                seen_anchor_refs.add(ref)
                r0_anchors.append({
                    "feature_ref": ref,
                    "kind": "gate",
                    "label": f"候选入口 {idx + 1}（路网节点 {n['node_ref']}）",
                    "verified": False,
                    "access": "unknown",
                    "open_conditions": None,
                    "review_status": "unverified",
                    "source_layer": "roads",
                    "geometry": n["geometry"],
                })

    # Build R1 origins (from non-crossing buildings snapped to nearest road node; NEVER set population=0)
    r1_origins: list[dict[str, Any]] = []
    if nodes_internal:
        for idx, b in enumerate(buildings_out[:60]):
            bg = plane.project(shape(b["geometry"]))
            near_ref, near_d = _nearest_node(bg.centroid, nodes_internal, max_dist_m=300.0)
            if near_ref is None:
                continue
            r1_origins.append({
                "ref": f"orig_{idx + 1:03d}",
                "node_ref": near_ref,
                "label": b["label"],
                "snap_distance_m": round(near_d, 2),
                "verified": False,
                "review_status": "unverified",
                "source_layer": "buildings",
            })

    # Build R1 facilities (from POIs snapped to nearest road node)
    r1_facilities: list[dict[str, Any]] = []
    if nodes_internal:
        for idx, (poi_id, pname, pcat, pg) in enumerate(pois_raw[:40]):
            near_ref, near_d = _nearest_node(plane.project(pg), nodes_internal, max_dist_m=300.0)
            if near_ref is None:
                continue
            r1_facilities.append({
                "ref": _clean_ref("fac", poi_id, idx + 1),
                "node_ref": near_ref,
                "label": pname,
                "category": pcat,
                "snap_distance_m": round(near_d, 2),
                "verified": False,
                "open_conditions": None,
                "review_status": "unverified",
                "source_layer": "poi",
            })

    # Build R1 candidates from plots, working anchors (courtyard/work_polygon), and clear non-locked buildings
    r1_candidates: list[dict[str, Any]] = []
    extra_nodes_r1: list[dict[str, Any]] = []

    def try_add_candidate(ref: str, label: str, mode: str, parcel_raw, source_layer: str) -> None:
        if not nodes_internal or len(r1_candidates) >= 24:
            return
        try:
            parcel_p = plane.project(parcel_raw)
        except Exception:
            return
        clipped_p = parcel_p.intersection(boundary_p)
        if clipped_p.is_empty or clipped_p.area < 4.0:
            return
        if clipped_p.geom_type == "GeometryCollection":
            polys = [g for g in clipped_p.geoms if g.geom_type in ("Polygon", "MultiPolygon") and g.area >= 4.0]
            if not polys:
                return
            clipped_p = unary_union(polys)
        if clipped_p.geom_type not in ("Polygon", "MultiPolygon") or not clipped_p.is_valid:
            return
        if locked_union is not None and clipped_p.intersects(locked_union):
            return
        gate_pt = _safe_interior_point(clipped_p, boundary_p)
        if gate_pt is None:
            return
        # Find nearest road node distinct from gate_pt (> 0.5m)
        best_node = None
        best_dist = math.inf
        for n in nodes_internal:
            d = float(gate_pt.distance(n["_proj"]))
            if 0.5 < d < best_dist and d <= 300.0:
                best_dist = d
                best_node = n
        if best_node is None:
            return
        width_m = 2.0
        link = LineString([(best_node["_proj"].x, best_node["_proj"].y), (gate_pt.x, gate_pt.y)])
        if not link.is_valid or not link.is_simple or link.length <= TOLERANCE_M:
            return
        corridor_p = link.buffer(width_m / 2.0 + 0.5, cap_style="round").intersection(boundary_p)
        if corridor_p.is_empty or not corridor_p.is_valid or corridor_p.geom_type not in ("Polygon", "MultiPolygon"):
            return
        footprint = link.buffer(width_m / 2.0, cap_style="flat")
        if not (boundary_p.covers(footprint) and corridor_p.covers(footprint)):
            return
        if locked_union is not None and (footprint.intersects(locked_union) or gate_pt.intersects(locked_union)):
            return
        gate_node_ref = f"gn_{ref}"
        extra_nodes_r1.append({
            "node_ref": gate_node_ref,
            "level": 0,
            "geometry": plane.output(gate_pt),
        })
        r1_candidates.append({
            "ref": ref,
            "mode": mode,
            "label": label,
            "parcel_ref": f"pcl_{ref}",
            "parcel": plane.output(clipped_p),
            "gate_node_ref": gate_node_ref,
            "from_node_ref": best_node["node_ref"],
            "approved_corridor": plane.output(corridor_p),
            "width_m": width_m,
            "proposed_walk_m": round(float(link.length), 2),
            "area_m2": round(float(clipped_p.area), 2),
            "allowed": False,
            "verified": False,
            "review_status": "unverified",
            "source_layer": source_layer,
        })

    for anc in anchor_items:
        if anc["kind"] in ("courtyard", "work_polygon"):
            props = anc.get("properties") or {}
            mode = props.get("mode") if props.get("mode") in ("reuse", "new") else "new"
            try_add_candidate(_clean_ref("cand_anc", anc["anchor_id"], len(r1_candidates) + 1), anc["label"], mode, shape(anc["geometry"]), "working_anchors")

    for pid_val, pname, pg in plots_raw:
        try_add_candidate(_clean_ref("cand_plot", pid_val, len(r1_candidates) + 1), pname, "new", pg, "plots")

    for ref, g, is_locked_hint, hname in raw_building_geoms:
        if not is_locked_hint and area.covers(g):
            try_add_candidate(_clean_ref("cand_bldg", ref[-10:], len(r1_candidates) + 1), hname or f"存量建筑 {ref[-6:]}", "reuse", g, "buildings")

    # CRS sanity check across extracted features
    sample_feats = [{"geometry": boundary_geojson}] + [
        {"geometry": b["geometry"]} for b in buildings_out[:50]
    ] + [{"geometry": e["geometry"]} for e in edges_out[:50]]
    crs_screen = screen_layer_crs_sanity(sample_feats, crs="EPSG:4326")

    gaps: list[str] = []
    if not buildings_out:
        gaps.append("NO_BUILDINGS_IN_BOUNDARY")
    if not edges_out:
        gaps.append("NO_ROADS_IN_BOUNDARY")
    if not r1_candidates:
        gaps.append("NO_CANDIDATE_SITES")
    if not any(c["mode"] == "reuse" for c in r1_candidates):
        gaps.append("MISSING_REUSE_CANDIDATE")
    if not any(c["mode"] == "new" for c in r1_candidates):
        gaps.append("MISSING_NEW_CANDIDATE")

    return {
        "status": "ok" if crs_screen["status"] != "blocked" else "blocked",
        "project_id": project_id,
        "project_version": project_version,
        "boundary_revision": boundary_revision,
        "boundary": boundary_geojson,
        "analysis_crs": plane.dst.to_string(),
        "crs_screen": crs_screen,
        "layer_counts": layer_counts,
        "working_anchor_count": len(anchor_items),
        "gaps": gaps,
        "notice": "草案对象均默认标为待核实（unverified），不会自动升级为通行或保护证据；请逐项核验并填写来源后编译进入推演。",
        "r0_draft": {
            "buildings": buildings_out,
            "anchors": r0_anchors,
            "walk_network": {
                "crs": "EPSG:4326",
                "nodes": nodes_out,
                "edges": edges_out,
                "barriers": [],
            },
            "suggested_walk_request": (
                {"start_ref": nodes_out[0]["node_ref"], "end_ref": nodes_out[-1]["node_ref"], "time": "09:00"}
                if len(nodes_out) >= 2
                else None
            ),
        },
        "r1_draft": {
            "profile": {"time": "09:00", "speed_mps": 1, "minutes": 15, "user_group": "pedestrian"},
            "walk_network": {
                "nodes": nodes_out + extra_nodes_r1,
                "edges": edges_out,
                "barriers": [],
            },
            "origins": r1_origins,
            "facilities": r1_facilities,
            "candidates": r1_candidates,
            "locked": locked_geoms,
        },
    }


def compile_verified_r0_site_data(draft: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
    """Compile explicitly user-reviewed items from an extracted draft into a schema-valid R0 site_data payload."""
    if not isinstance(review, dict) or review.get("human_verified") is not True:
        raise HTTPException(422, "必须先勾选人工核验确认，才能编译 R0 现场资料。")
    source_ref = str(review.get("source_ref") or "").strip()
    if not source_ref or len(source_ref) > 160:
        raise HTTPException(422, "请填写有效的数据调查来源说明（source_ref，1–160 字符）。")

    r0 = draft.get("r0_draft") or {}
    bldg_index = {b["feature_ref"]: b for b in r0.get("buildings", [])}
    anchor_index = {a["feature_ref"]: a for a in r0.get("anchors", [])}
    net_raw = r0.get("walk_network") or {}
    node_index = {n["node_ref"]: n for n in net_raw.get("nodes", [])}
    edge_index = {e["edge_ref"]: e for e in net_raw.get("edges", [])}

    features: list[dict[str, Any]] = []

    # 1. Verified buildings
    for item in review.get("buildings") or []:
        if not isinstance(item, dict) or item.get("verified") is not True:
            continue
        ref = item.get("feature_ref")
        src = bldg_index.get(ref)
        if src is None or src.get("locked"):
            continue
        status = item.get("protection_status")
        if status not in ("clear", "protected"):
            raise HTTPException(422, f"建筑 {ref} 必须明确标注保护状态（clear 或 protected）。")
        ev_source = str(item.get("evidence_source") or source_ref).strip()[:160]
        features.append({
            "type": "Feature",
            "geometry": src["geometry"],
            "properties": {
                "feature_ref": ref,
                "kind": "building",
                "verified": True,
                "condition_verified": True,
                "protection_status": status,
                "evidence_source": ev_source,
            },
        })

    # 2. Optional verified anchors & walk network
    include_walk = bool(review.get("include_walk_network"))
    anchor_reviews = [a for a in (review.get("anchors") or []) if isinstance(a, dict) and a.get("include", True)]
    if anchor_reviews:
        include_walk = True

    walk_request = review.get("walk_request") or r0.get("suggested_walk_request")
    if include_walk:
        if (not isinstance(walk_request, dict)
                or walk_request.get("start_ref") not in node_index
                or walk_request.get("end_ref") not in node_index
                or walk_request.get("start_ref") == walk_request.get("end_ref")
                or is_open_at("always", walk_request.get("time")) is not True):
            raise HTTPException(422, "启用步行网络核验时，需指定两个不同的路网起终点与有效时段（如 09:00）。")

        for item in anchor_reviews:
            ref = item.get("feature_ref")
            src = anchor_index.get(ref)
            if src is None or not _REF_SAFE.fullmatch(ref):
                continue
            verified = item.get("verified") is True
            access = item.get("access") if item.get("access") in ("open", "closed") else "unknown"
            open_cond = item.get("open_conditions") if verified else None
            if verified and access == "open" and is_open_at(open_cond, walk_request["time"]) is None:
                open_cond = "always"
            features.append({
                "type": "Feature",
                "geometry": src["geometry"],
                "properties": {
                    "feature_ref": ref,
                    "kind": src["kind"],
                    "verified": verified,
                    "locked": False if verified else True,
                    "access": access if verified else "unknown",
                    "open_conditions": open_cond,
                },
            })

        edge_review_map = {
            e["edge_ref"]: e
            for e in (review.get("edges") or [])
            if isinstance(e, dict) and e.get("edge_ref") in edge_index
        }
        compiled_edges = []
        used_nodes = {walk_request["start_ref"], walk_request["end_ref"]}
        for eref, esrc in edge_index.items():
            rev = edge_review_map.get(eref)
            adm = "unknown"
            open_rule = None
            if rev is not None:
                raw_adm = rev.get("access_status")
                if raw_adm in ("verified", "unknown", "closed"):
                    adm = raw_adm
                if adm == "verified":
                    open_rule = rev.get("open_conditions") or "always"
                    if is_open_at(open_rule, walk_request["time"]) is None:
                        raise HTTPException(422, f"路段 {eref} 的开放时段格式无效。")
            used_nodes.update((esrc["from_ref"], esrc["to_ref"]))
            compiled_edges.append({
                "edge_ref": eref,
                "from_ref": esrc["from_ref"],
                "to_ref": esrc["to_ref"],
                "geometry": esrc["geometry"],
                "level": 0,
                "bidirectional": True,
                "access_status": adm,
                "open_conditions": open_rule,
                "allowed_groups": ["pedestrian"],
                "stitched": False,
                "inferred": False,
            })
        compiled_nodes = [node_index[nref] for nref in sorted(used_nodes) if nref in node_index]

    if not features and not include_walk:
        raise HTTPException(422, "请至少勾选核实 1 栋建筑，或启用步行网络与锚点核验。")

    site_data: dict[str, Any] = {
        "source_ref": source_ref,
        "human_verified": True,
        "features": {"type": "FeatureCollection", "features": features},
    }
    if include_walk:
        site_data["walk_network"] = {
            "crs": "EPSG:4326",
            "nodes": compiled_nodes,
            "edges": compiled_edges,
            "barriers": [],
        }
        site_data["walk_request"] = {
            "start_ref": walk_request["start_ref"],
            "end_ref": walk_request["end_ref"],
            "time": walk_request["time"],
        }
    return site_data


def compile_verified_r1_survey(draft: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
    """Compile explicitly user-reviewed items from an extracted draft into a schema-valid R1 survey."""
    if not isinstance(review, dict) or review.get("human_verified") is not True:
        raise HTTPException(422, "必须先勾选人工核验确认，才能编译 15 分钟生活圈调查资料。")
    source_label = str(review.get("source_label") or review.get("source_ref") or "").strip()
    source_date = str(review.get("source_date") or date.today().isoformat()).strip()
    if not source_label or len(source_label) > 120:
        raise HTTPException(422, "请填写有效调查来源名称（1–120 字符）。")
    try:
        date.fromisoformat(source_date)
    except ValueError:
        raise HTTPException(422, "调查日期格式必须为 YYYY-MM-DD。") from None

    ev_ref = "src_field_review_1"
    r1 = draft.get("r1_draft") or {}
    profile = review.get("profile") or r1.get("profile") or {"time": "09:00", "speed_mps": 1, "minutes": 15, "user_group": "pedestrian"}
    net_raw = r1.get("walk_network") or {}
    nodes_raw = net_raw.get("nodes", [])
    edge_index = {e["edge_ref"]: e for e in net_raw.get("edges", [])}
    fac_index = {f["ref"]: f for f in r1.get("facilities", [])}
    orig_index = {o["ref"]: o for o in r1.get("origins", [])}
    cand_index = {c["ref"]: c for c in r1.get("candidates", [])}

    edge_rev_map = {
        e["edge_ref"]: e
        for e in (review.get("edges") or [])
        if isinstance(e, dict) and e.get("edge_ref") in edge_index
    }
    compiled_edges = []
    for eref, esrc in edge_index.items():
        rev = edge_rev_map.get(eref)
        adm = rev.get("access_status") if rev and rev.get("access_status") in ("verified", "unknown", "closed") else "unknown"
        open_cond = (rev.get("open_conditions") or "always") if adm == "verified" else None
        edge_obj: dict[str, Any] = {
            "edge_ref": eref,
            "from_ref": esrc["from_ref"],
            "to_ref": esrc["to_ref"],
            "level": 0,
            "bidirectional": True,
            "access_status": adm,
            "open_conditions": open_cond,
            "geometry": esrc["geometry"],
            "evidence_refs": [ev_ref] if adm == "verified" else [],
        }
        compiled_edges.append(edge_obj)

    compiled_facilities = []
    for item in review.get("facilities") or []:
        if not isinstance(item, dict) or item.get("ref") not in fac_index:
            continue
        fsrc = fac_index[item["ref"]]
        verified = item.get("verified") is True
        fac_obj: dict[str, Any] = {
            "ref": fsrc["ref"],
            "node_ref": fsrc["node_ref"],
            "verified": verified,
            "open_conditions": (item.get("open_conditions") or "always") if verified else None,
            "evidence_refs": [ev_ref],
        }
        cap = item.get("capacity")
        if type(cap) is int and cap >= 0:
            fac_obj["capacity"] = cap
        compiled_facilities.append(fac_obj)

    compiled_origins = []
    origin_reviews = review.get("origins")
    if isinstance(origin_reviews, list):
        for item in origin_reviews:
            if not isinstance(item, dict) or item.get("ref") not in orig_index or item.get("verified") is not True:
                continue
            osrc = orig_index[item["ref"]]
            orig_obj: dict[str, Any] = {
                "ref": osrc["ref"],
                "node_ref": osrc["node_ref"],
                "evidence_refs": [ev_ref],
            }
            pop = item.get("population")
            if type(pop) is int and pop >= 0:
                orig_obj["population"] = pop
            compiled_origins.append(orig_obj)

    compiled_candidates = []
    for item in review.get("candidates") or []:
        if not isinstance(item, dict) or item.get("ref") not in cand_index:
            continue
        csrc = cand_index[item["ref"]]
        mode = item.get("mode") if item.get("mode") in ("reuse", "new") else csrc["mode"]
        allowed = item.get("allowed") is True
        cand_obj: dict[str, Any] = {
            "ref": csrc["ref"],
            "mode": mode,
            "parcel_ref": csrc["parcel_ref"],
            "parcel": csrc["parcel"],
            "gate_node_ref": csrc["gate_node_ref"],
            "from_node_ref": csrc["from_node_ref"],
            "approved_corridor": csrc["approved_corridor"],
            "width_m": csrc["width_m"],
            "evidence_refs": [ev_ref],
            "allowed": allowed,
        }
        cap = item.get("capacity")
        if type(cap) is int and cap >= 0:
            cand_obj["capacity"] = cap
        compiled_candidates.append(cand_obj)

    return {
        "source_manifest": [{"ref": ev_ref, "label": source_label, "date": source_date}],
        "profile": {
            "time": str(profile.get("time") or "09:00"),
            "speed_mps": profile.get("speed_mps", 1),
            "minutes": 15,
            "user_group": "pedestrian",
        },
        "walk_network": {
            "nodes": nodes_raw,
            "edges": compiled_edges,
            "barriers": [],
        },
        "origins": compiled_origins,
        "facilities": compiled_facilities,
        "candidates": compiled_candidates,
        "locked": list(r1.get("locked") or []),
    }
