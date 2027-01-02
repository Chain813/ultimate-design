"""Adversarial & contract tests for China GIS catalog (A3+), B2+ 3D OSM fusion, and C2 exact Space Syntax."""

from __future__ import annotations

import json
import math
from pathlib import Path
import struct
import zipfile

from fastapi.testclient import TestClient
import geopandas as gpd
import numpy as np
import pytest
import rustworkx as rx
from shapely.geometry import LineString, Polygon

from desktop.backend.main import create_app
from src.core.spatial_engine_v2 import SpatialEngineV2
from src.core.syntax_solver import (
    build_road_graph_edges,
    depthmapx_integration_from_sum,
    solve_space_syntax_exact,
)
from src.engines.china_gis_catalog import (
    CHINA_OSM_PROVINCES,
    DATA_REPO,
    WGS84_PRJ_WKT,
    download_provinces_osm_batch,
    import_local_osm_zip,
    inspect_shapefile_dir,
    parse_geofabrik_readme_snapshot,
    resolve_province_selection,
    safe_extract_zip,
)
from src.utils.geo_transform import gcj02_to_wgs84_safe, out_of_china_gcj02, transform_geojson_gcj02_to_wgs84


def _legacy_syntax_oracle(
    n_seg: int,
    edge_set: set[tuple[int, int]],
    centroids_m: np.ndarray,
    lengths_m: np.ndarray,
) -> dict[str, np.ndarray]:
    """Reference O(N^2) all-pairs implementation kept strictly in tests as mathematical oracle."""
    g_topo = rx.PyGraph()
    g_metric = rx.PyGraph()
    g_topo.add_nodes_from(range(n_seg))
    g_metric.add_nodes_from(range(n_seg))
    te, me = [], []
    for u, v in edge_set:
        c_dist = math.hypot(centroids_m[u, 0] - centroids_m[v, 0], centroids_m[u, 1] - centroids_m[v, 1])
        step_m = max(8.0, min(c_dist, 0.35 * (lengths_m[u] + lengths_m[v]), 95.0))
        te.append((u, v, 1.0))
        me.append((u, v, float(step_m)))
    if te:
        g_topo.add_edges_from(te)
        g_metric.add_edges_from(me)
    raw_choice = dict(rx.betweenness_centrality(g_topo, normalized=True))
    topo_dists = rx.all_pairs_dijkstra_path_lengths(g_topo, lambda _: 1.0)
    metric_dists = rx.all_pairs_dijkstra_path_lengths(g_metric, lambda w: float(w))
    max_rc = max((float(v) for v in raw_choice.values()), default=0.0)
    r400 = np.zeros(n_seg)
    r800 = np.zeros(n_seg)
    rn = np.zeros(n_seg)
    ch = np.zeros(n_seg)
    conn = np.zeros(n_seg, dtype=np.int32)
    for i in range(n_seg):
        conn[i] = int(g_topo.degree(i))
        ch[i] = round(float(raw_choice.get(i, 0.0)) / max_rc, 6) if max_rc > 1e-12 else 0.0
        tm = dict(topo_dists[i]) if i in topo_dists else {}
        mm = dict(metric_dists[i]) if i in metric_dists else {}
        rn_s = [float(d) for j, d in tm.items() if j != i and d > 0]
        rn[i] = depthmapx_integration_from_sum(sum(rn_s), len(rn_s) + 1)
        r4_s = [float(tm[j]) for j, dm in mm.items() if j != i and dm <= 400.0 and j in tm and tm[j] > 0]
        r400[i] = depthmapx_integration_from_sum(sum(r4_s), len(r4_s) + 1)
        r8_s = [float(tm[j]) for j, dm in mm.items() if j != i and dm <= 800.0 and j in tm and tm[j] > 0]
        r800[i] = depthmapx_integration_from_sum(sum(r8_s), len(r8_s) + 1)
    return {"int_r400": r400, "int_r800": r800, "int_rn": rn, "choice_norm": ch, "connectivity": conn}


def _create_synthetic_osm_dir(osm_dir: Path) -> Path:
    """Create a clean miniature OSM Shapefile directory around Changchun (125.30..125.36, 43.87..43.92)."""
    osm_dir.mkdir(parents=True, exist_ok=True)
    # Buildings: one inside user boundary [125.32..125.34, 43.88..43.90], two outside
    b_gdf = gpd.GeoDataFrame(
        {
            "osm_id": ["101", "102", "103"],
            "code": [1500, 1500, 1500],
            "fclass": ["building", "building", "building"],
            "name": ["红线内旧OSM建筑", "红线外写字楼", "红线外住宅"],
            "type": ["residential", "office", "apartments"],
        },
        geometry=[
            Polygon([(125.325, 43.885), (125.326, 43.885), (125.326, 43.886), (125.325, 43.886)]),
            Polygon([(125.345, 43.885), (125.346, 43.885), (125.346, 43.886), (125.345, 43.886)]),
            Polygon([(125.312, 43.885), (125.313, 43.885), (125.313, 43.886), (125.312, 43.886)]),
        ],
        crs="EPSG:4326",
    )
    b_gdf.to_file(osm_dir / "gis_osm_buildings_a_free_1.shp", encoding="utf-8")

    # Roads: one crosses straight through the redline (will become MULTILINESTRING after ST_Difference!)
    # plus one outside ground road, plus one elevated bridge crossing near boundary
    r_gdf = gpd.GeoDataFrame(
        {
            "osm_id": ["201", "202", "203", "204"],
            "code": [5113, 5122, 5113, 5153],
            "fclass": ["primary", "residential", "primary", "footway"],
            "name": ["跨红线主干道", "外围支路", "高架桥", "外围步行小径"],
            "ref": ["", "", "", ""],
            "oneway": ["B", "B", "B", "B"],
            "maxspeed": [60, 40, 80, 0],
            "layer": [0, 0, 1, 0],
            "bridge": ["F", "F", "T", "F"],
            "tunnel": ["F", "F", "F", "F"],
        },
        geometry=[
            LineString([(125.310, 43.890), (125.350, 43.890)]),
            LineString([(125.345, 43.880), (125.345, 43.900)]),
            LineString([(125.34005, 43.895), (125.348, 43.895)]),
            LineString([(125.345, 43.890), (125.347, 43.892)]),
        ],
        crs="EPSG:4326",
    )
    r_gdf.to_file(osm_dir / "gis_osm_roads_free_1.shp", encoding="utf-8")

    # Landuse: large polygon covering both inside and outside redline + a self-intersecting bowtie
    lu_gdf = gpd.GeoDataFrame(
        {
            "osm_id": ["301", "302"],
            "code": [7201, 7202],
            "fclass": ["residential", "park"],
            "name": ["大片住区", "畸形公园"],
        },
        geometry=[
            Polygon([(125.310, 43.875), (125.350, 43.875), (125.350, 43.905), (125.310, 43.905)]),
            Polygon([(125.344, 43.876), (125.348, 43.880), (125.344, 43.880), (125.348, 43.876)]),
        ],
        crs="EPSG:4326",
    )
    lu_gdf.to_file(osm_dir / "gis_osm_landuse_a_free_1.shp", encoding="utf-8")

    # Water: two polygons (avoid truncation warning)
    w_gdf = gpd.GeoDataFrame(
        {"osm_id": ["401", "402"], "code": [8200, 8200], "fclass": ["water", "water"], "name": ["北湖", "南河"]},
        geometry=[
            Polygon([(125.343, 43.893), (125.346, 43.893), (125.346, 43.896), (125.343, 43.896)]),
            Polygon([(125.312, 43.893), (125.315, 43.893), (125.315, 43.896), (125.312, 43.896)]),
        ],
        crs="EPSG:4326",
    )
    w_gdf.to_file(osm_dir / "gis_osm_water_a_free_1.shp", encoding="utf-8")

    for shp in osm_dir.glob("*.shp"):
        shp.with_suffix(".cpg").write_text("UTF-8\n", encoding="ascii")

    (osm_dir / "README").write_text(
        "This file contains OpenStreetMap data as of 2026-12-10T21:21:29Z\n",
        encoding="utf-8",
    )
    (osm_dir / "dataset_metadata.json").write_text(
        json.dumps({"data_year": "2026", "snapshot_date": "2026-12-10", "province_id": "jilin", "region": "吉林省"}, ensure_ascii=False),
        encoding="utf-8",
    )
    return osm_dir


def test_catalog_34_provinces_and_year_parsing():
    assert len(CHINA_OSM_PROVINCES) == 34
    names = {p.name_zh for p in CHINA_OSM_PROVINCES}
    assert {"中国台湾省", "中国香港特别行政区", "中国澳门特别行政区", "吉林省", "北京市"}.issubset(names)
    assert DATA_REPO == "Chain813/ultimate-design-gis-data"
    iso, dt = parse_geofabrik_readme_snapshot("This file contains OpenStreetMap data as of 2026-12-10T21:21:29Z")
    assert iso == "2026-12-10T21:21:29Z"
    assert dt == "2026-12-10"


@pytest.mark.parametrize("readme", ["", "Generated 2023-09-03", "as of 2023-02-30T03:12:00Z"])
def test_unverified_readme_does_not_invent_snapshot(readme):
    assert parse_geofabrik_readme_snapshot(readme) == ("", "")


def test_mount_preserves_date_precision_through_fusion(tmp_path):
    engine = SpatialEngineV2(projects_root=tmp_path / "projects")
    pid = "date_probe"
    engine.create_project(pid, pid, clone_default=False, bbox=[125.32, 43.88, 125.34, 43.90])
    folder = _create_synthetic_osm_dir(tmp_path / "osm")
    for supplied, expected in [
        ({}, ("", "")), ({"data_year": "2023"}, ("2023", "")),
        ({"snapshot_date": "2023-09-03"}, ("2023", "2023-09-03")),
    ]:
        (folder / "dataset_metadata.json").write_text(json.dumps(supplied), encoding="utf-8")
        meta = engine.mount_osm_context(folder, project_id=pid)
        assert (meta["data_year"], meta["snapshot_date"]) == expected
        db = engine._get_connection(pid)
        for name in ("osm_context_buildings", "fused_mvt_buildings", "fused_mvt_roads"):
            rows = db.execute(f"SELECT DISTINCT data_year, snapshot_date FROM {name} WHERE data_source='osm_context'").fetchall()
            assert rows == [expected]
    with pytest.raises(ValueError, match="冲突"):
        engine.mount_osm_context(folder, project_id=pid, data_year="2021")


def test_gcj02_to_wgs84_safe_preserves_taiwan_and_shifts_mainland():
    # Taipei (Taiwan) must NOT be shifted by mainland GCJ-02 offset
    assert out_of_china_gcj02(121.5654, 25.0330) is True
    tw_lng, tw_lat = gcj02_to_wgs84_safe(121.5654, 25.0330)
    assert tw_lng == pytest.approx(121.5654, abs=1e-9)
    assert tw_lat == pytest.approx(25.0330, abs=1e-9)

    # Distant South China Sea reef (<18N) must NOT be shifted
    assert out_of_china_gcj02(112.3386, 16.8342) is True

    # Changchun Mainland (GCJ-02 -> WGS-84 shifts west by ~0.006-0.008 deg)
    assert out_of_china_gcj02(125.3245, 43.8868) is False
    cc_lng, cc_lat = gcj02_to_wgs84_safe(125.3245, 43.8868)
    assert 0.004 < (125.3245 - cc_lng) < 0.010

    # GeoJSON recursive conversion preserves Taiwan feature and converts Mainland feature + center
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "吉林省", "center": [125.3245, 43.8868]},
                "geometry": {"type": "Polygon", "coordinates": [[[125.3245, 43.8868], [125.3345, 43.8868], [125.3345, 43.8968], [125.3245, 43.8868]]]},
            },
            {
                "type": "Feature",
                "properties": {"name": "中国台湾省", "center": [121.5091, 25.0443]},
                "geometry": {"type": "Polygon", "coordinates": [[[121.5091, 25.0443], [121.6, 25.0443], [121.6, 25.1], [121.5091, 25.0443]]]},
            },
        ],
    }
    converted = transform_geojson_gcj02_to_wgs84(fc)
    assert converted["features"][0]["properties"]["center"][0] < 125.320
    assert converted["features"][1]["properties"]["center"][0] == pytest.approx(121.5091, abs=1e-6)


def test_zip_slip_blocked_and_shapefile_corruption_auditor(tmp_path: Path):
    # 1. Zip Slip attack must be rejected
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "pwned")
    with pytest.raises(ValueError, match="路径穿越"):
        safe_extract_zip(evil_zip, tmp_path / "extract")

    # 2. Auditor detects false PROJCS .prj + corrupted .shx header + truncated water_a
    osm_dir = _create_synthetic_osm_dir(tmp_path / "osm_bad")
    # Overwrite roads .prj with Web Mercator while coordinates are WGS-84 degrees
    (osm_dir / "gis_osm_roads_free_1.prj").write_text(
        'PROJCS["WGS_1984_Web_Mercator_Auxiliary_Sphere",GEOGCS["GCS_WGS_1984",UNIT["Degree",0.017453]],UNIT["Meter",1.0]]',
        encoding="utf-8",
    )
    # Corrupt buildings .shx header length to mismatch actual size
    shx_path = osm_dir / "gis_osm_buildings_a_free_1.shx"
    raw_shx = bytearray(shx_path.read_bytes())
    raw_shx[24:28] = struct.pack(">i", 999999)
    shx_path.write_bytes(bytes(raw_shx))

    audit = inspect_shapefile_dir(osm_dir)
    assert audit["status"] == "error"
    msgs = "\n".join(i["message"] for i in audit["issues"])
    assert "DefineProjection" in msgs
    assert ".shx" in msgs

    # 3. Clean ZIP import succeeds and registers exact snapshot date
    clean_dir = _create_synthetic_osm_dir(tmp_path / "osm_clean")
    clean_zip = tmp_path / "jilin-2026-12-free.shp.zip"
    with zipfile.ZipFile(clean_zip, "w") as zf:
        for f in clean_dir.iterdir():
            if f.is_file() and f.name != "dataset_metadata.json":
                zf.write(f, f.name)
    imp = import_local_osm_zip(clean_zip, download_root=tmp_path / "dl_root")
    assert imp["metadata"]["snapshot_date"] == "2026-12-10"
    assert imp["metadata"]["data_year"] == "2026"
    assert imp["audit"]["status"] == "ok"


def test_c2_exact_syntax_matches_legacy_oracle_zero_error():
    rng = np.random.default_rng(2026)
    n = 240
    centroids = rng.uniform(0.0, 1400.0, size=(n, 2))
    lengths = rng.uniform(15.0, 380.0, size=n)
    edges: set[tuple[int, int]] = set()
    # Irregular cyclic component with shortcuts where metric shortest != topological shortest
    for i in range(190):
        if i + 1 < 190:
            edges.add((i, i + 1))
        if i + 12 < 190:
            edges.add((i, i + 12))
        if i % 6 == 0 and i + 25 < 190:
            edges.add((i, i + 25))
    # Star component
    for j in range(195, 210):
        edges.add((194, j))
    # Ring component
    for j in range(215, 229):
        edges.add((j, j + 1))
    edges.add((215, 229))
    # 2-node tiny component + isolated nodes
    edges.add((231, 232))

    ref = _legacy_syntax_oracle(n, edges, centroids, lengths)
    got = solve_space_syntax_exact(n, edges, centroids, lengths)

    for key in ("int_r400", "int_r800", "int_rn", "choice_norm", "connectivity"):
        max_diff = float(np.max(np.abs(ref[key] - got[key])))
        assert max_diff == 0.0, f"Oracle mismatch on {key}: max_diff={max_diff}"


def test_cross_source_bridge_1to1_and_grade_separation():
    # Seg 0 (user ground road ending at x=100, y=0 pointing east)
    # Seg 1 (osm ground road starting at x=106, y=0 pointing east -> 6m gap, aligned! SHOULD BRIDGE)
    # Seg 2 (osm elevated bridge starting at x=104, y=0 -> closer 4m, BUT bridge='T' & layer=1! MUST REJECT)
    # Seg 3 (osm perpendicular alley at x=105, y=1 pointing north -> 90 deg angle! MUST REJECT)
    segs = [
        [(0.0, 0.0), (100.0, 0.0)],
        [(106.0, 0.0), (200.0, 0.0)],
        [(104.0, 0.0), (200.0, 0.0)],
        [(105.0, 1.0), (105.0, 80.0)],
    ]
    sources = ["user", "osm_context", "osm_context", "osm_context"]
    fclasses = ["primary", "primary", "primary", "residential"]
    bridges = ["F", "F", "T", "F"]
    tunnels = ["F", "F", "F", "F"]
    layers = [0, 0, 1, 0]

    edges, synthetic = build_road_graph_edges(
        segs,
        sources,
        fclasses,
        bridges,
        tunnels,
        layers,
        snap_tolerance_m=2.5,
        enable_cross_source_bridge=True,
        bridge_tolerance_m=12.0,
    )
    assert (0, 1) in edges
    assert (0, 2) not in edges
    assert (0, 3) not in edges
    assert len(synthetic) == 1
    assert synthetic[0]["is_synthetic"] is True
    assert synthetic[0]["distance_m"] == pytest.approx(6.0, abs=0.1)


def test_b2_materialized_fusion_masking_dump_and_metric_isolation(tmp_path: Path):
    engine = SpatialEngineV2(projects_root=tmp_path / "projects")
    proj_id = "partial_site_test"
    engine.create_project(proj_id, name="局部精测测试", city="长春市", clone_default=False)

    # Create partial user precision data ONLY inside [125.32..125.34, 43.88..43.90]
    u_dir = tmp_path / "user_data"
    u_dir.mkdir()
    bdy = u_dir / "boundary.geojson"
    gpd.GeoDataFrame(
        {"name": ["研究区红线"]},
        geometry=[Polygon([(125.320, 43.880), (125.340, 43.880), (125.340, 43.900), (125.320, 43.900)])],
        crs="EPSG:4326",
    ).to_file(bdy, driver="GeoJSON")

    plots_f = u_dir / "plots.geojson"
    gpd.GeoDataFrame(
        {"objectid": [1], "name": ["核心地块A"]},
        geometry=[Polygon([(125.322, 43.882), (125.335, 43.882), (125.335, 43.895), (125.322, 43.895)])],
        crs="EPSG:4326",
    ).to_file(plots_f, driver="GeoJSON")

    ubldg = u_dir / "buildings.geojson"
    gpd.GeoDataFrame(
        {"floor": [6.0]},
        geometry=[Polygon([(125.324, 43.884), (125.325, 43.884), (125.325, 43.885), (125.324, 43.885)])],
        crs="EPSG:4326",
    ).to_file(ubldg, driver="GeoJSON")

    uroads = u_dir / "roads.geojson"
    gpd.GeoDataFrame(
        {"name": ["精测主干道", "精测次干道"], "fclass": ["primary", "secondary"]},
        geometry=[
            LineString([(125.32005, 43.890), (125.33995, 43.890)]),
            LineString([(125.330, 43.8801), (125.330, 43.8999)]),
        ],
        crs="EPSG:4326",
    ).to_file(uroads, driver="GeoJSON")

    engine.ingest_local_layers(
        {"boundary": bdy, "plots": plots_f, "buildings": ubldg, "roads": uroads},
        project_id=proj_id,
    )
    baseline_plots = engine.build_fused_plots_table(proj_id)
    assert len(baseline_plots) == 1
    baseline_bldg_count = baseline_plots[0]["bldg_count"]
    baseline_far = baseline_plots[0]["far"]

    # Mount 2km OSM context around the partial site
    osm_dir = _create_synthetic_osm_dir(tmp_path / "osm_jilin")
    meta = engine.mount_osm_context(osm_dir, buffer_m=2000.0, project_id=proj_id)
    assert meta["mounted"] is True
    assert meta["snapshot_date"] == "2026-12-10"

    conn = engine._get_connection(proj_id)
    # 1. Buildings: 1 user inside + ONLY 2 outside OSM buildings (inside OSM building excluded!)
    b_rows = conn.execute("SELECT data_source, COUNT(*) FROM fused_mvt_buildings GROUP BY data_source").fetchall()
    b_counts = dict(b_rows)
    assert b_counts.get("user") == 1
    assert b_counts.get("osm_context") == 2

    # 2. Roads: crossing OSM road split into 2 independent LINESTRINGs via ST_Dump (NO MULTILINESTRING!)
    geom_types = {
        r[0]
        for r in conn.execute("SELECT DISTINCT ST_GeometryType(geom) FROM fused_mvt_roads WHERE data_source = 'osm_context'").fetchall()
    }
    assert "MULTILINESTRING" not in geom_types
    assert "LINESTRING" in geom_types

    # 3. Quantitative plot metrics MUST NOT be polluted by mounted 2km OSM buildings!
    after_plots = engine.build_fused_plots_table(proj_id)
    assert after_plots[0]["bldg_count"] == baseline_bldg_count
    assert after_plots[0]["far"] == pytest.approx(baseline_far, abs=1e-6)

    # 4. Explicit confirmed_empty on water prevents OSM from filling redline, while outside water remains
    upd = engine.update_osm_context_settings(layer_states={"water": "confirmed_empty"}, project_id=proj_id)
    assert upd["fused_counts"]["water"]["status"] == "confirmed_empty"

    # 5. Space Syntax with boundary + 800m buffer + OSM fusion + cross-source stitching
    syn = engine.analyze_full_network_syntax(
        project_id=proj_id,
        scope_mode="boundary",
        buffer_m=800.0,
        include_osm_context=True,
        include_footpaths=True,
    )
    assert syn["summary"]["scope_mode"] == "boundary"
    assert syn["summary"]["buffer_m"] == 800.0
    assert syn["summary"]["include_osm_context"] is True
    assert syn["summary"]["osm_data_year"] == "2026-12-10"
    assert syn["summary"]["computed_segments"] >= syn["summary"]["total_segments"]
    assert syn["summary"]["stitched_crossings"] >= 1

    # 6. Space Syntax with custom drawn polygon + OOM guardrail
    custom_poly = {
        "type": "Feature",
        "properties": {},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[125.318, 43.885], [125.342, 43.885], [125.342, 43.895], [125.318, 43.895], [125.318, 43.885]]],
        },
    }
    syn_custom = engine.analyze_full_network_syntax(
        project_id=proj_id,
        scope_mode="custom_polygon",
        scope_polygon=custom_poly,
        include_osm_context=True,
    )
    assert syn_custom["summary"]["scope_mode"] == "custom_polygon"
    assert syn_custom["summary"]["total_segments"] >= 2

    with pytest.raises(ValueError, match="安全计算上限"):
        engine.analyze_full_network_syntax(project_id=proj_id, include_osm_context=True, max_segments=1)

    # 7. Unmount clears context cleanly
    cleared = engine.clear_osm_context(proj_id)
    assert cleared["mounted"] is False


def test_gis_catalog_and_mvt_nocache_api_contracts(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr("src.config.paths.get_writable_gis_downloads_dir", lambda: tmp_path / "gis_dl")
    monkeypatch.setattr("src.engines.china_gis_catalog.get_writable_gis_downloads_dir", lambda: tmp_path / "gis_dl")

    app = create_app()
    with TestClient(app) as client:
        # 1. Catalog endpoint returns 34 provinces + 2021 admin notice + official links
        r_cat = client.get("/api/v1/gis-catalog/catalog")
        assert r_cat.status_code == 200
        cat = r_cat.json()
        assert cat["osm"]["province_count"] == 34
        assert cat["admin_boundary"]["data_year"] == "2021"
        assert len(cat["admin_boundary"]["official_links"]) >= 2

        # 2. MVT tile returns Cache-Control: no-cache and supports v & include_osm_context query params
        r_tile = client.get("/api/v1/diagnosis/tiles/buildings/14/14011/6018.pbf?v=99&include_osm_context=1")
        assert r_tile.status_code == 200
        assert "no-cache" in r_tile.headers.get("cache-control", "").lower()

        # 3. Spatial syntax endpoint stays backward compatible with empty POST body
        r_syn = client.post("/api/v1/diagnosis/spatial-syntax/run")
        assert r_syn.status_code == 200
        syn_body = r_syn.json()
        assert syn_body["status"] == "ok"
        assert "project_version" in syn_body
        assert syn_body["summary"]["total_segments"] > 0

        # 4. Invalid custom_polygon without geometry returns HTTP 422
        r_bad = client.post("/api/v1/diagnosis/spatial-syntax/run", json={"scope_mode": "custom_polygon"})
        assert r_bad.status_code == 422

        # 5. Batch OSM download endpoint rejects empty/invalid selection & custom URL on multi-province
        r_batch_empty = client.post("/api/v1/gis-catalog/download/osm-batch", json={})
        assert r_batch_empty.status_code == 400
        r_batch_custom = client.post(
            "/api/v1/gis-catalog/download/osm-batch",
            json={"province_ids": ["jilin", "liaoning"], "source": "custom"},
        )
        assert r_batch_custom.status_code == 400


def test_batch_multi_province_and_national_osm_download(tmp_path: Path, monkeypatch):
    # 1. Selection resolution supports single, multi-province (dedup + adcode), and national ('all' -> 34)
    all_entries = resolve_province_selection(scope="all")
    assert len(all_entries) == 34
    assert len(resolve_province_selection(["all"])) == 34

    multi = resolve_province_selection(["jilin", "220000", "liaoning", "taiwan"])
    assert [e.id for e in multi] == ["jilin", "liaoning", "taiwan"]

    with pytest.raises(ValueError):
        resolve_province_selection(["unknown-province"])

    # 2. Pre-seed jilin locally so skip_existing=True skips it and only downloads liaoning
    dl_root = tmp_path / "batch_root"
    jilin_dir = dl_root / "normalized" / "osm" / "2026-12" / "jilin"
    jilin_dir.mkdir(parents=True, exist_ok=True)
    (jilin_dir / "dataset_metadata.json").write_text(
        json.dumps(
            {
                "dataset_id": "osm-cn-220000-2026-12",
                "kind": "osm_province",
                "province_id": "jilin",
                "region": "吉林省",
                "snapshot_date": "2026-12-09",
                "extract_dir": str(jilin_dir),
                "audit": {"status": "ok", "layer_count": 18, "issue_count": 0},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    called_ids: list[str] = []

    def _fake_download(pid: str, **kwargs):
        called_ids.append(pid)
        cb = kwargs.get("progress_cb")
        if cb:
            cb(50, f"mock {pid}")
        out_dir = dl_root / "normalized" / "osm" / "2026-12" / pid
        out_dir.mkdir(parents=True, exist_ok=True)
        return {
            "status": "ok",
            "metadata": {"region": pid, "snapshot_date": "2026-12-09", "size_bytes": 1024},
            "output_path": str(out_dir),
        }

    monkeypatch.setattr("src.engines.china_gis_catalog.download_province_osm", _fake_download)

    res = download_provinces_osm_batch(
        ["jilin", "liaoning", "heilongjiang"],
        skip_existing=True,
        download_root=dl_root,
    )
    assert res["status"] == "ok"
    assert res["total"] == 3
    assert res["skipped_count"] == 1
    assert res["succeeded_count"] == 2
    assert called_ids == ["liaoning", "heilongjiang"]

    # 3. Disk-space preflight raises clear OSError when free space is insufficient
    monkeypatch.setattr("src.engines.china_gis_catalog.check_disk_space", lambda _p, _need: (False, 512 * 1024 * 1024))
    with pytest.raises(OSError, match="剩余空间不足"):
        download_provinces_osm_batch(scope="all", skip_existing=False, download_root=dl_root)


def test_audit_regressions_blank_project_bridges_fujian_and_null_payload(tmp_path: Path, monkeypatch):
    # 1. Fujian Pingtan coast (119.78, 25.50) must be shifted (Mainland GCJ-02), while Taiwan & Penghu stay preserved
    assert out_of_china_gcj02(119.78, 25.50) is False
    assert out_of_china_gcj02(121.56, 25.03) is True
    assert out_of_china_gcj02(119.57, 23.57) is True

    # 2. Empty folder & 0-byte .shx caught as error; dotted filename sidecar resolution works
    empty_dir = tmp_path / "empty_shp"
    empty_dir.mkdir()
    assert inspect_shapefile_dir(empty_dir)["status"] == "error"

    dotted_dir = tmp_path / "dotted_shp"
    dotted_dir.mkdir()
    gdf = gpd.GeoDataFrame({"name": ["a"]}, geometry=[Polygon([(125.3, 43.8), (125.31, 43.8), (125.31, 43.81), (125.3, 43.81)])], crs="EPSG:4326")
    gdf.to_file(dotted_dir / "admin.2021.shp", encoding="utf-8")
    (dotted_dir / "admin.2021.cpg").write_text("UTF-8\n", encoding="ascii")
    assert inspect_shapefile_dir(dotted_dir)["status"] == "ok"

    # Zero-byte .shx fails as error
    (dotted_dir / "admin.2021.shx").write_bytes(b"")
    assert inspect_shapefile_dir(dotted_dir)["status"] == "error"

    # 3. Same-source OSM bridge (layer=1) connects cleanly to its ground approaches (layer=0) at shared endpoints
    segs = [
        [(0.0, 0.0), (50.0, 0.0)],    # Approach West (layer=0)
        [(50.0, 0.0), (120.0, 0.0)],  # Bridge (layer=1, bridge=T)
        [(120.0, 0.0), (170.0, 0.0)], # Approach East (layer=0)
        [(85.0, -40.0), (85.0, 40.0)],# Ground road passing UNDER bridge mid-span (layer=0)
    ]
    edges, _ = build_road_graph_edges(
        segs,
        sources=["osm_context"] * 4,
        fclasses=["primary"] * 4,
        bridges=["F", "T", "F", "F"],
        tunnels=["F"] * 4,
        layers=[0, 1, 0, 0],
        snap_tolerance_m=2.5,
        enable_cross_source_bridge=False,
    )
    assert (0, 1) in edges and (1, 2) in edges, "Bridge must connect to ground approaches at exact shared endpoints"
    assert (1, 3) not in edges, "Elevated bridge must NOT snap to ground road passing underneath"

    # 4. Blank project (ONLY boundary, NO buildings/roads/water/rails) + atomic wrong-province mount guard
    engine = SpatialEngineV2(projects_root=tmp_path / "blank_projects")
    pid = "blank_boundary_only"
    engine.create_project(project_id=pid, name="空白红线工程", city="长春", clone_default=False)
    b_path = tmp_path / "blank_boundary.geojson"
    gpd.GeoDataFrame(
        {"name": ["红线"]},
        geometry=[Polygon([(125.320, 43.880), (125.340, 43.880), (125.340, 43.900), (125.320, 43.900)])],
        crs="EPSG:4326",
    ).to_file(b_path, driver="GeoJSON")
    engine.ingest_local_file("boundary", str(b_path), project_id=pid)

    # Zero-road blank project must return empty bytes on MVT tile instead of CatalogException
    assert engine.get_mvt_tile("road_syntax_v2", 14, 14011, 6018, project_id=pid) == b""

    osm_dir = _create_synthetic_osm_dir(tmp_path / "osm_blank")
    meta = engine.mount_osm_context(osm_dir, buffer_m=2000.0, project_id=pid)
    assert meta["mounted"] is True
    assert meta["fused_counts"]["buildings"]["osm_context"] > 0

    # Wrong-province (far away) mount must fail with ValueError AND preserve existing mount intact!
    far_osm = tmp_path / "osm_far"
    far_osm.mkdir()
    gpd.GeoDataFrame(
        {"osm_id": ["9"], "code": [1500], "fclass": ["building"], "name": ["远方"], "type": ["residential"]},
        geometry=[Polygon([(113.2, 23.1), (113.21, 23.1), (113.21, 23.11), (113.2, 23.11)])],
        crs="EPSG:4326",
    ).to_file(far_osm / "gis_osm_buildings_a_free_1.shp", encoding="utf-8")
    with pytest.raises(ValueError, match="未检索到任何"):
        engine.mount_osm_context(far_osm, buffer_m=2000.0, project_id=pid)
    # Previous mount must still be intact
    status_after = engine.get_osm_context_status(pid)
    assert status_after["mounted"] is True
    assert status_after["fused_counts"]["buildings"]["osm_context"] > 0

    # 5. API null tolerance + culture alias contract
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    app = create_app()
    with TestClient(app) as client:
        r_null = client.post("/api/v1/diagnosis/spatial-syntax/run", json={"buffer_m": None, "snap_tolerance_m": None})
        assert r_null.status_code == 200


def test_auto_hydrate_reuses_local_osm_province_cache(tmp_path: Path, monkeypatch):
    """Ensure auto-hydrate detects `kind='osm_province'` + `extract_dir` cache and skips network download."""
    from desktop.backend.job_manager import get_job_manager
    from desktop.backend.routers import building_extract as bldg_router
    from desktop.backend.routers import gis_catalog as gis_router
    from src.engines import gba_buildings

    dl_root = tmp_path / "gis_dl"
    osm_dir = _create_synthetic_osm_dir(dl_root / "normalized" / "osm" / "2026-12" / "jilin")
    meta = json.loads((osm_dir / "dataset_metadata.json").read_text(encoding="utf-8"))
    meta.update({"kind": "osm_province", "province_id": "jilin", "extract_dir": str(osm_dir)})
    (osm_dir / "dataset_metadata.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    eng = SpatialEngineV2(projects_root=tmp_path / "hydrate_projects")
    # switch_project updates process-global foreground state. Restore it with the fixture.
    from src.core import runtime_adapter
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", runtime_adapter.get_active_project_id())
    monkeypatch.setattr(runtime_adapter, "_PROJECT_STATES", {})
    pid = "hydrate_cache_hit"
    eng.create_project(project_id=pid, name="缓存复用测试", city="长春", clone_default=False)
    eng.switch_project(pid)

    called_download = False

    def _forbid_download(*_args, **_kwargs):
        nonlocal called_download
        called_download = True
        raise AssertionError("Should reuse cached osm_province instead of downloading")

    monkeypatch.setattr(gis_router, "download_province_osm", _forbid_download)
    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: eng)
    monkeypatch.setattr(
        gba_buildings,
        "query_gba_buildings_for_bbox",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("offline_skip")),
    )
    monkeypatch.setattr(bldg_router, "_apply_extracted_buildings_to_project", lambda **_kwargs: {})

    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    app = create_app()
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/gis-catalog/auto-hydrate",
            json={
                "project_id": pid,
                "province_code": "220000",
                "city_name": "长春市",
                "bbox": [125.320, 43.880, 125.340, 43.900],
                "download_root": str(dl_root),
            },
        )
        assert resp.status_code == 200
        job_id = resp.json()["job_id"]

    import time

    mgr = get_job_manager()
    job = None
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        job = mgr.get_job(job_id)
        if job and job.get("status") in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.05)
    assert job is not None
    assert job["status"] == "succeeded", f"Auto-hydrate job failed: {job}"
    assert called_download is False
    assert job["result"]["shp_mounted"] is True
    assert eng.get_osm_context_status(pid)["mounted"] is True


def test_gba_cn_mirror_priority_and_404_fallback(tmp_path: Path, monkeypatch):
    """Verify GBA 2025 tries domestic OSS/mirror first and falls back to upstream on 404/error."""
    import src.engines.gba_buildings as gba_mod
    from tests.desktop.test_udes01_05_building_extraction_and_range import (
        _build_synthetic_gba_parquet,
        _start_gba_range_server,
    )

    tile_name = "e125_n45_e130_n40.parquet"
    raw_pq = _build_synthetic_gba_parquet(
        tmp_path / tile_name,
        [("g1", "osm", 18.0, 2.0, Polygon([(125.330, 43.890), (125.331, 43.890), (125.331, 43.891), (125.330, 43.891)]))],
    )
    server, upstream_url = _start_gba_range_server(tile_name, raw_pq)
    # Start a second server hosting ONLY a different tile so requesting `tile_name` returns 404 on mirror
    empty_server, mirror_url = _start_gba_range_server("e000_n05_e005_n00.parquet", raw_pq)
    try:
        monkeypatch.setenv("UD_GBA_CN_MIRROR_URL", mirror_url)
        monkeypatch.setattr(gba_mod, "_DEFAULT_GBA_UPSTREAM_URL", upstream_url)
        monkeypatch.setattr(gba_mod, "GBA_BASE_URL", upstream_url)

        cands = gba_mod.get_gba_candidate_base_urls()
        assert cands == [mirror_url, upstream_url]

        res = gba_mod.query_gba_buildings_for_bbox((125.329, 43.889, 125.332, 43.892))
        assert res["summary"]["building_count"] == 1
        assert res["geojson"]["features"][0]["properties"]["height_m"] == 18.0
    finally:
        server.shutdown()
        empty_server.shutdown()
