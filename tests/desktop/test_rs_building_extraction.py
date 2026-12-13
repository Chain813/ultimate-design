"""Comprehensive tests for Phase 2 Remote-Sensing 3D Building Extraction Suite (A1 + A2 + C + Rust).

Covers:
  1. Static guard: zero Streamlit imports in new engines & router.
  2. Engine A1 (GlobalBuildingAtlas 2025): 5-deg tile math, real HTTP Range + PyArrow row-group
     pruning against an in-process Range HTTP server, `-999` sentinel filtering & GeoJSON export.
  3. Pure-std Rust C-ABI kernel (`rs_building_kernel.dll`): exact parity vs pure Python fallback
     for MBI, Moore-neighbor contour tracing, and parallel batch shadow photogrammetry.
  4. Engine C (GeoTIFF + shadow photogrammetry): pure-Python EPSG:4326 and UTM EPSG:32651 GeoTIFF
     parsing + height/floor recovery accuracy within +/-15% at 45-deg sun altitude.
  5. Engine A2 (Local 62-City archive): deduplication, `.skp`/`.jpg` exclusion, active-city matching,
     and live `7z` lazy GeoParquet conversion on `澳门建筑数据.rar` (when present on host).
  6. Three-domain 3D building context enrichment (`osm_context_buildings` real-height upgrade
     without touching Domain 1 user `buildings`).
  7. FastAPI `/api/v1/building-extract/*` route authentication, upload, inspect, extract & validation.
"""

from __future__ import annotations

import ast
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
import zipfile

from fastapi.testclient import TestClient
import geopandas as gpd
import numpy as np
from PIL import Image, TiffImagePlugin
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from scipy import ndimage
from shapely.geometry import Polygon, box

from desktop.backend.main import create_app
from src.engines.city62_buildings import (
    convert_city62_to_parquet,
    extract_city62_for_bbox,
    scan_city62_catalog,
)
from src.engines.gba_buildings import (
    gba_tile_names_for_bbox,
    query_gba_buildings_for_bbox,
    save_gba_extraction,
)
from src.engines.rs_imagery_extractor import (
    _estimate_shadow_mask,
    _measure_building_shadow_length_px,
    _rust_measure_shadows_batch,
    _rust_trace_moore_contour,
    _trace_component_polygon_px,
    compute_solar_angles,
    extract_buildings_from_imagery,
    get_rs_kernel_status,
    inspect_rs_imagery,
    segment_buildings_mbi,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_geotiff(
    path: Path,
    rgb: np.ndarray,
    *,
    origin_x: float,
    origin_y: float,
    pixel_w: float,
    pixel_h: float,
    epsg: int,
) -> None:
    """Write a minimal standards-compliant GeoTIFF using PIL TiffTags (no rasterio required)."""
    img = Image.fromarray(rgb)
    info = TiffImagePlugin.ImageFileDirectory_v2()
    # Tag 33550: ModelPixelScaleTag (ScaleX, ScaleY, ScaleZ)
    info[33550] = (float(pixel_w), float(pixel_h), 0.0)
    # Tag 33922: ModelTiepointTag (I, J, K, X, Y, Z)
    info[33922] = (0.0, 0.0, 0.0, float(origin_x), float(origin_y), 0.0)
    # Tag 34735: GeoKeyDirectoryTag (Version=1, KeyRev=1, MinorRev=0, NumKeys=2)
    key_id = 2048 if epsg in (4326, 4490) else 3072
    model_type = 2 if epsg in (4326, 4490) else 1
    info[34735] = (1, 1, 0, 2, 1024, 0, 1, model_type, key_id, 0, 1, int(epsg))
    img.save(path, format="TIFF", tiffinfo=info)


def test_no_streamlit_imports_in_building_extract_modules() -> None:
    targets = [
        REPO_ROOT / "src" / "engines" / "gba_buildings.py",
        REPO_ROOT / "src" / "engines" / "city62_buildings.py",
        REPO_ROOT / "src" / "engines" / "rs_imagery_extractor.py",
        REPO_ROOT / "desktop" / "backend" / "routers" / "building_extract.py",
    ]
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "streamlit" not in alias.name.lower(), f"Forbidden streamlit import in {path}"
            elif isinstance(node, ast.ImportFrom):
                assert "streamlit" not in (node.module or "").lower(), f"Forbidden streamlit import in {path}"


def test_gba_tile_naming_and_cross_tile_bbox() -> None:
    assert gba_tile_names_for_bbox(125.32, 43.88, 125.35, 43.91) == ["e125_n45_e130_n40.parquet"]
    assert gba_tile_names_for_bbox(113.53, 22.18, 113.56, 22.21) == ["e110_n25_e115_n20.parquet"]
    cross = gba_tile_names_for_bbox(119.95, 29.95, 120.05, 30.05)
    assert len(cross) == 4
    assert set(cross) == {
        "e115_n30_e120_n25.parquet",
        "e115_n35_e120_n30.parquet",
        "e120_n30_e125_n25.parquet",
        "e120_n35_e125_n30.parquet",
    }


def test_gba_query_over_http_range_server_and_sentinel_filter(tmp_path: Path) -> None:
    """Serve a real GeoParquet tile with 2 row groups over HTTP Range and verify pruning + sentinel handling."""
    tile_name = "e125_n45_e130_n40.parquet"
    tile_file = tmp_path / tile_name

    # Row group 0: far away (should be pruned by row-group bbox statistics)
    g_far = box(128.10, 41.10, 128.101, 41.101)
    # Row group 1: inside target site (1 valid height + 1 sentinel -999)
    g_ok = box(125.330, 43.890, 125.331, 43.891)
    g_bad_h = box(125.332, 43.892, 125.333, 43.893)

    bbox_type = pa.struct([("xmin", pa.float64()), ("ymin", pa.float64()), ("xmax", pa.float64()), ("ymax", pa.float64())])
    schema = pa.schema([
        ("id", pa.string()),
        ("source", pa.string()),
        ("height", pa.float64()),
        ("var", pa.float64()),
        ("bbox", bbox_type),
        ("geometry", pa.binary()),
    ])

    def _make_tbl(rows: list[tuple[str, str, float, float, Any]]) -> pa.Table:
        return pa.table(
            {
                "id": [r[0] for r in rows],
                "source": [r[1] for r in rows],
                "height": [r[2] for r in rows],
                "var": [r[3] for r in rows],
                "bbox": [
                    {"xmin": r[4].bounds[0], "ymin": r[4].bounds[1], "xmax": r[4].bounds[2], "ymax": r[4].bounds[3]}
                    for r in rows
                ],
                "geometry": [r[4].wkb for r in rows],
            },
            schema=schema,
        )

    with pq.ParquetWriter(tile_file, schema) as writer:
        writer.write_table(_make_tbl([("far1", "osm", 15.0, 4.0, g_far)]))
        writer.write_table(_make_tbl([("ok1", "osm", 22.4, 9.0, g_ok), ("bad1", "ms", -999.0, 0.0, g_bad_h)]))

    raw_bytes = tile_file.read_bytes()

    class _RangeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_HEAD(self) -> None:
            if self.path.endswith(tile_name):
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw_bytes)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

        def do_GET(self) -> None:
            if not self.path.endswith(tile_name):
                self.send_response(404)
                self.end_headers()
                return
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes="):
                start_s, end_s = rng[6:].split("-", 1)
                start = int(start_s)
                end = int(end_s) if end_s else len(raw_bytes) - 1
                chunk = raw_bytes[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(raw_bytes)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw_bytes)))
                self.end_headers()
                self.wfile.write(raw_bytes)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        res = query_gba_buildings_for_bbox(
            (125.325, 43.885, 125.340, 43.900),
            base_url=f"http://127.0.0.1:{port}",
            floor_height_m=3.2,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert res["summary"]["building_count"] == 2
    assert res["summary"]["valid_height_count"] == 1
    feats = {f["properties"]["gba_id"]: f["properties"] for f in res["geojson"]["features"]}
    assert feats["ok1"]["height_m"] == 22.4
    assert feats["ok1"]["floor"] == 7
    assert feats["ok1"]["height_estimated"] is False
    assert feats["bad1"]["height_estimated"] is True
    assert feats["bad1"]["height_m"] == 12.0

    saved = save_gba_extraction(res, tag="unit_test", download_root=tmp_path)
    assert saved.is_file()
    loaded = json.loads(saved.read_text(encoding="utf-8"))
    assert len(loaded["features"]) == 2


def test_rust_vs_python_mbi_contour_shadow_exact_parity() -> None:
    status = get_rs_kernel_status()
    assert status["rust_available"] is True, f"Expected compiled Rust DLL to be loaded: {status}"
    assert status["version"] == 100

    H, W = 256, 256
    rgb = np.full((H, W, 3), 118, dtype=np.uint8)
    for gy in range(3):
        for gx in range(3):
            r0 = 42 + gy * 70
            c0 = 40 + gx * 72
            sh = 10 + (gx + gy) * 3
            rgb[r0 - sh : r0, c0 : c0 + 26] = [25, 28, 32]
            rgb[r0 : r0 + 22, c0 : c0 + 26] = [232, 228, 222]

    m_py, p_py = segment_buildings_mbi(rgb, 0.5, use_rust=False)
    m_rs, p_rs = segment_buildings_mbi(rgb, 0.5, use_rust=True)

    assert float(np.abs(p_py[36:-36, 36:-36] - p_rs[36:-36, 36:-36]).max()) < 1e-5
    iou = float((m_py & m_rs).sum()) / max(1.0, float((m_py | m_rs).sum()))
    assert iou >= 0.999

    labeled, n_comp = ndimage.label(m_rs)
    slices = ndimage.find_objects(labeled)
    shadow_mask = _estimate_shadow_mask(rgb, m_rs)
    comps = []
    for cid in range(1, n_comp + 1):
        sl = slices[cid - 1]
        if sl is None:
            continue
        r0, r1, c0, c1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
        comps.append((cid, (r0, r1, c0, c1), labeled[r0:r1, c0:c1] == cid))
    assert len(comps) >= 9

    for _cid, (r0, _r1, c0, _c1), cm in comps:
        assert _rust_trace_moore_contour(cm, r0, c0) == _trace_component_polygon_px(cm, r0, c0)

    s_py = [_measure_building_shadow_length_px(cm, b[0], b[2], shadow_mask, m_rs, 0.0, -1.0, 80) for _, b, cm in comps]
    s_rs = _rust_measure_shadows_batch(
        labeled, shadow_mask, m_rs, [c[0] for c in comps], [c[1] for c in comps], 0.0, -1.0, 80
    )
    assert s_rs is not None
    for idx in range(len(comps)):
        assert abs(s_py[idx][0] - float(s_rs[0][idx])) < 1e-9
        assert abs(s_py[idx][1] - float(s_rs[1][idx])) < 1e-9


def test_synthetic_geotiff_wgs84_and_utm_shadow_photogrammetry(tmp_path: Path) -> None:
    """Verify GeoTIFF CRS parsing (WGS-84 & UTM 51N) + exact shadow height inversion at sun_alt=45 deg."""
    alt, az = compute_solar_angles(43.89, 125.33, "2025-06-15T10:30:00")
    assert 40.0 <= alt <= 75.0
    assert 80.0 <= az <= 170.0

    # 256x256 @ 1.0 m/px ground resolution
    H, W = 256, 256
    rgb = np.full((H, W, 3), 120, dtype=np.uint8)
    # Building A: 24m x 28m footprint, shadow 10px (10m) due North -> H = 10 * tan(45) = 10.0m (~3 floors)
    rgb[70:80, 48:76] = [26, 28, 30]
    rgb[80:104, 48:76] = [235, 232, 226]
    # Building B: 24m x 28m footprint, shadow 20px (20m) due North -> H = 20 * tan(45) = 20.0m (~6 floors)
    rgb[110:130, 150:178] = [26, 28, 30]
    rgb[130:154, 150:178] = [235, 232, 226]

    # 1) UTM Zone 51N GeoTIFF (EPSG:32651, 1.0 m/px)
    utm_tif = tmp_path / "site_utm51n.tif"
    _write_geotiff(utm_tif, rgb, origin_x=687000.0, origin_y=4862500.0, pixel_w=1.0, pixel_h=1.0, epsg=32651)
    utm_info = inspect_rs_imagery(utm_tif)
    assert utm_info["georeferenced"] is True
    assert utm_info["crs"] == "EPSG:32651"
    assert utm_info["bbox"] is not None
    assert 125.0 <= utm_info["bbox"][0] <= 126.0
    assert 43.0 <= utm_info["bbox"][1] <= 44.5
    assert 0.90 <= utm_info["gsd_m_per_px"] <= 1.10

    # 2) Run full extraction on UTM GeoTIFF with sun due South (az=180 -> shadow due North), alt=45 deg
    res = extract_buildings_from_imagery(
        utm_tif,
        method="mbi",
        sun_altitude_deg=45.0,
        sun_azimuth_deg=180.0,
        floor_height_m=3.2,
        fuse_gba_prior=False,
        use_rust=True,
        download_root=tmp_path,
    )
    assert res["summary"]["acceleration"] == "rust_cdylib"
    feats = sorted(res["geojson"]["features"], key=lambda f: f["properties"]["height_m"])
    assert len(feats) == 2
    h_small = feats[0]["properties"]["height_m"]
    h_tall = feats[1]["properties"]["height_m"]
    assert 8.5 <= h_small <= 11.8, f"Expected ~10m building, got {h_small}m"
    assert 17.5 <= h_tall <= 22.5, f"Expected ~20m building, got {h_tall}m"
    assert feats[0]["properties"]["height_method"] == "shadow_geometry"
    assert feats[1]["properties"]["height_method"] == "shadow_geometry"
    assert Path(res["output_path"]).is_file()


def test_city62_scan_dedup_and_optional_real_macau_rar(tmp_path: Path) -> None:
    """Verify 62-city deduplication, clutter exclusion, and real 7z lazy convert on local Macau RAR if present."""
    synth_dir = tmp_path / "city62_src"
    synth_dir.mkdir()
    # Create synthetic shp for 长春 + duplicate (1) + non-building .skp/.jpg clutter
    gdf = gpd.GeoDataFrame(
        {"Floor": [3, 6, 12]},
        geometry=[
            box(125.330, 43.890, 125.331, 43.891),
            box(125.332, 43.890, 125.333, 43.891),
            box(125.350, 43.910, 125.351, 43.911),
        ],
        crs="EPSG:4326",
    )
    cc_dir = synth_dir / "长春建筑数据"
    cc_dir.mkdir()
    gdf.to_file(cc_dir / "长春.shp")
    (synth_dir / "长春建筑轮廓数据(1).rar").write_bytes(b"fake-dup")
    (synth_dir / "南京市中心建筑轮廓.skp").write_bytes(b"skp-clutter")
    (synth_dir / "海报.jpg").write_bytes(b"jpg-clutter")

    cat = scan_city62_catalog(source_dir=synth_dir, download_root=tmp_path, active_city_hint="长春市示范基地")
    assert cat["city_count"] == 1
    assert cat["cities"][0]["city"] == "长春"
    assert cat["cities"][0]["source_format"] == "dir"
    assert cat["cities"][0]["recommended"] is True

    # Convert & clip to bbox covering only the first 2 buildings
    ext = extract_city62_for_bbox(
        ["长春"],
        bbox=(125.329, 43.889, 125.335, 43.892),
        source_dir=synth_dir,
        download_root=tmp_path,
        include_geojson=True,
    )
    assert ext["summary"]["building_count"] == 2
    assert ext["summary"]["mean_floor"] == 4.5
    assert ext["summary"]["max_height_m"] == 19.2

    # Live integration check on host's real Macau RAR archive (fast ~1.5 MB) when available
    real_dir = Path(r"E:\资料\全国62个城市模型，需要转换")
    if (real_dir / "澳门建筑数据.rar").is_file():
        conv = convert_city62_to_parquet("澳门", source_dir=real_dir, download_root=tmp_path)
        assert conv["metadata"]["feature_count"] > 1000
        assert conv["metadata"]["mean_floor"] >= 2.0
        assert Path(conv["parquet_path"]).is_file()


def test_osm_context_building_enrichment_preserves_domain1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Enriching Domain 2 osm_context_buildings must upgrade real heights outside redline without altering Domain 1."""
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path / "ud_data"))
    from src.core.spatial_engine_v2 import SpatialEngineV2

    eng = SpatialEngineV2()
    proj_id = "test_enrich_p2"
    eng.create_project(proj_id, "高度增强测试", city="长春", clone_default=False)

    # Domain 1: Redline + 1 authoritative user building inside redline (height 16m, 5F)
    bnd = tmp_path / "boundary.geojson"
    bnd.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"name": "红线"}, "geometry": Polygon([(125.330, 43.890), (125.334, 43.890), (125.334, 43.894), (125.330, 43.894)]).__geo_interface__}],
        }),
        encoding="utf-8",
    )
    user_b = tmp_path / "user_buildings.geojson"
    user_b.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"floor": 5, "height_m": 16.0}, "geometry": box(125.331, 43.891, 125.332, 43.892).__geo_interface__}],
        }),
        encoding="utf-8",
    )
    eng.ingest_local_file("boundary", bnd, project_id=proj_id)
    eng.ingest_local_file("buildings", user_b, project_id=proj_id)
    ver_before = eng.get_project_version(proj_id)

    # Domain 2 enrichment GeoJSON: 1 building INSIDE redline (must be masked out!) + 1 OUTSIDE (must keep 32.5m real height!)
    gba_geo = tmp_path / "gba.geojson"
    gba_geo.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"height_m": 25.0, "floor": 8, "height_estimated": False}, "geometry": box(125.3315, 43.8915, 125.3325, 43.8925).__geo_interface__},
                {"type": "Feature", "properties": {"height_m": 32.5, "floor": 10, "height_estimated": False}, "geometry": box(125.336, 43.891, 125.337, 43.892).__geo_interface__},
            ],
        }),
        encoding="utf-8",
    )
    meta = eng.enrich_osm_context_buildings(
        gba_geo,
        source_label="gba_2025",
        data_year="2025",
        snapshot_date="2025",
        project_id=proj_id,
    )
    assert meta["project_version"] > ver_before
    assert meta["building_context_source"] == "gba_2025"

    conn = eng._get_connection(proj_id)
    # Domain 1 untouched
    d1_rows = conn.execute("SELECT COUNT(*), AVG(height_m) FROM buildings").fetchone()
    assert d1_rows == (1, 16.0)
    # Domain 3 fused table has exactly 1 user building + 1 outside GBA building with real height_estimated=FALSE
    fused = conn.execute(
        "SELECT data_source, height_m, height_estimated FROM fused_mvt_buildings ORDER BY data_source"
    ).fetchall()
    assert len(fused) == 2
    by_src = {r[0]: (r[1], r[2]) for r in fused}
    assert by_src["user"] == (16.0, False)
    assert by_src["osm_context"] == (32.5, False)


def test_building_extract_fastapi_routes_and_upload_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = "test-p2-token-999"
    monkeypatch.setenv("UD_SESSION_TOKEN", token)
    app = create_app()
    client = TestClient(app)
    headers = {"X-UD-Token": token}

    # Unauthenticated must return 401
    assert client.get("/api/v1/building-extract/status").status_code == 401

    st = client.get("/api/v1/building-extract/status", headers=headers)
    assert st.status_code == 200
    body = st.json()
    assert body["rust_kernel"]["rust_available"] is True
    assert body["gba"]["data_year"] == "2025"

    # Invalid target_mode & oversized GBA bbox must fail loudly with 422
    bad_mode = client.post(
        "/api/v1/building-extract/gba/extract",
        headers=headers,
        json={"target_mode": "invalid_target", "bbox": [125.32, 43.88, 125.33, 43.89]},
    )
    assert bad_mode.status_code == 422

    too_big = client.post(
        "/api/v1/building-extract/gba/extract",
        headers=headers,
        json={"target_mode": "export_only", "bbox": [125.0, 43.0, 126.0, 44.0], "buffer_m": 0},
    )
    assert too_big.status_code == 422

    # Upload a small GeoTIFF -> inspect -> async extract (export_only so active project is untouched)
    rgb = np.full((128, 128, 3), 120, dtype=np.uint8)
    rgb[32:44, 46:72] = [25, 28, 30]
    rgb[44:66, 46:72] = [235, 232, 226]
    tif_path = tmp_path / "mini_aerial.tif"
    _write_geotiff(tif_path, rgb, origin_x=125.330, origin_y=43.895, pixel_w=0.00001, pixel_h=0.00001, epsg=4326)

    with tif_path.open("rb") as fp:
        up = client.post(
            "/api/v1/building-extract/imagery/upload",
            headers=headers,
            files={"file": ("mini_aerial.tif", fp, "image/tiff")},
        )
    assert up.status_code == 200
    up_json = up.json()
    assert up_json["inspect"]["georeferenced"] is True
    assert up_json["inspect"]["crs"] == "EPSG:4326"

    ext_req = client.post(
        "/api/v1/building-extract/imagery/extract",
        headers=headers,
        json={
            "image_path": up_json["saved_path"],
            "method": "mbi",
            "sun_altitude_deg": 45.0,
            "sun_azimuth_deg": 180.0,
            "fuse_gba_prior": False,
            "target_mode": "export_only",
            "download_root": str(tmp_path),
        },
    )
    assert ext_req.status_code == 200
    job_id = ext_req.json()["job_id"]

    # Poll job to completion
    final_job: dict[str, Any] = {}
    for _ in range(40):
        jr = client.get(f"/api/v1/system/jobs/{job_id}", headers=headers).json()
        final_job = jr.get("job") or jr
        if final_job.get("status") in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.15)
    assert final_job.get("status") == "succeeded", f"Extraction job failed: {final_job}"
    assert final_job["result"]["summary"]["building_count"] >= 1
    assert final_job["result"]["summary"]["acceleration"] == "rust_cdylib"


def test_audit_regressions_utm_precision_tz_jacob_city62_and_router_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression suite covering every P0/P1 finding from the two parallel Phase 2 audits."""
    from pyproj import Transformer
    from src.engines.city62_buildings import _normalize_city_buildings_gdf

    # 1. Timezone-aware UTC 'Z' timestamp must match equivalent CST (+8) solar angles exactly
    alt_cst, az_cst = compute_solar_angles(43.89, 125.33, "2025-06-15T10:30:00")
    alt_utc, az_utc = compute_solar_angles(43.89, 125.33, "2025-06-15T02:30:00Z")
    assert abs(alt_cst - alt_utc) < 0.05
    assert abs(az_cst - az_utc) < 0.05

    # 2. Jacob's stopping criterion: 1-px spur at top-left returning through start_pt must NOT drop rest of shape
    spur = np.zeros((10, 10), dtype=bool)
    spur[1, 3] = True  # start pixel
    spur[2, 3] = True
    spur[3:8, 2:8] = True  # main body below the 1-px neck
    c_py = _trace_component_polygon_px(spur, 0, 0)
    c_rs = _rust_trace_moore_contour(spur, 0, 0)
    assert c_rs == c_py
    # Must visit bottom row y=7 (would stop at y=2 without Jacob's criterion!)
    assert max(pt[1] for pt in c_rs) == 7.0

    # 3. Projected UTM 51N GeoTIFF must map pixels via exact affine+pyproj (< 1.5m error vs 57m bbox drift)
    H, W = 256, 256
    rgb = np.full((H, W, 3), 120, dtype=np.uint8)
    # Place building near top-right corner (outside 24px border halo) where UTM convergence is largest
    rgb[30:40, 198:224] = [26, 28, 30]
    rgb[40:64, 198:224] = [235, 232, 226]
    utm_tif = tmp_path / "corner_utm51n.tif"
    ox, oy = 687000.0, 4862500.0
    _write_geotiff(utm_tif, rgb, origin_x=ox, origin_y=oy, pixel_w=1.0, pixel_h=1.0, epsg=32651)
    res = extract_buildings_from_imagery(
        utm_tif,
        method="mbi",
        sun_altitude_deg=45.0,
        sun_azimuth_deg=180.0,
        fuse_gba_prior=False,
        use_rust=True,
        download_root=tmp_path,
    )
    assert len(res["geojson"]["features"]) == 1
    poly = Polygon(res["geojson"]["features"][0]["geometry"]["coordinates"][0])
    # Exact expected center in UTM 51N: col ~ 211.0, row ~ 52.0
    tr = Transformer.from_crs("EPSG:32651", "EPSG:4326", always_xy=True)
    exp_lon, exp_lat = tr.transform(ox + 211.0, oy - 52.0)
    err_m = (((poly.centroid.x - exp_lon) * 80300.0) ** 2 + ((poly.centroid.y - exp_lat) * 111132.0) ** 2) ** 0.5
    assert err_m < 2.0, f"Projected UTM GeoTIFF positional drift too large: {err_m:.2f} m"

    # 4. City62 missing .prj with projected meters must raise ValueError; Floor<=0 must NOT clamp to 1F real
    bad_crs_gdf = gpd.GeoDataFrame({"Floor": [5]}, geometry=[box(687000, 4862000, 687020, 4862020)])
    with pytest.raises(ValueError, match="缺少 .prj"):
        _normalize_city_buildings_gdf(bad_crs_gdf, "测试城")

    sent_gdf = gpd.GeoDataFrame(
        {"Floor": [0, -999, 6]},
        geometry=[
            box(125.330, 43.890, 125.331, 43.891),
            box(125.332, 43.890, 125.333, 43.891),
            box(125.334, 43.890, 125.335, 43.891),
        ],
        crs="EPSG:4326",
    )
    norm = _normalize_city_buildings_gdf(sent_gdf, "测试城")
    assert list(norm["floor"]) == [3, 3, 6]
    assert list(norm["height_estimated"]) == [True, True, False]

    # 5. Router strict 422 guards: NaN float, meter bbox, corrupt image upload (zero orphan leak!)
    token = "test-p2-audit-token"
    monkeypatch.setenv("UD_SESSION_TOKEN", token)
    client = TestClient(create_app())
    headers = {"X-UD-Token": token}

    assert client.post(
        "/api/v1/building-extract/gba/extract",
        headers=headers,
        json={"bbox": [687000, 4862000, 687500, 4862500]},
    ).status_code == 422
    assert client.post(
        "/api/v1/building-extract/gba/extract",
        headers=headers,
        json={"bbox": [125.32, 43.88, 125.33, 43.89], "buffer_m": "nan"},
    ).status_code == 422

    bad_up = client.post(
        "/api/v1/building-extract/imagery/upload",
        headers=headers,
        params={"download_root": str(tmp_path)},
        files={"file": ("fake.tif", b"not-a-valid-tiff-payload", "image/tiff")},
    )
    assert bad_up.status_code == 422
    # Corrupt upload must be unlinked cleanly (no orphan disk leak)
    upload_dir = tmp_path / "rs_imagery_uploads"
    assert not list(upload_dir.glob("*")) if upload_dir.exists() else True


def test_candidate_rust_dll_paths_prioritizes_overlay_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hot-update workspace-patch/ Rust DLL must precede installed ROOT_DIR copy and deduplicate cleanly."""
    import src.engines.rs_imagery_extractor as rs_mod

    lib_name = (
        "rs_building_kernel.dll"
        if os.name == "nt"
        else ("librs_building_kernel.dylib" if sys.platform == "darwin" else "librs_building_kernel.so")
    )
    monkeypatch.delenv("UD_RS_KERNEL_PATH", raising=False)

    overlay_root = tmp_path / "hot-bundle" / "workspace-patch"
    install_root = tmp_path / "installed-app" / "workspace"
    fake_module_file = overlay_root / "src" / "engines" / "rs_imagery_extractor.py"

    monkeypatch.setattr(rs_mod, "__file__", str(fake_module_file))
    monkeypatch.setattr(rs_mod, "ROOT_DIR", install_root)

    cands = rs_mod._candidate_rust_dll_paths()
    expected_overlay = overlay_root.resolve() / "native" / "rs_building_kernel" / "bin" / lib_name
    expected_install = install_root / "native" / "rs_building_kernel" / "bin" / lib_name

    assert cands[0] == expected_overlay
    assert cands[1] == expected_install
    assert cands.index(expected_overlay) < cands.index(expected_install)

    # When module root equals ROOT_DIR, the bin path must be deduplicated cleanly
    monkeypatch.setattr(rs_mod, "ROOT_DIR", overlay_root.resolve())
    deduped = rs_mod._candidate_rust_dll_paths()
    norm_keys = [os.path.normcase(str(p.resolve())) for p in deduped]
    assert len(norm_keys) == len(set(norm_keys))
    assert deduped[0] == expected_overlay

    # Explicit UD_RS_KERNEL_PATH env override still takes highest precedence
    custom_dll = tmp_path / "custom" / lib_name
    monkeypatch.setenv("UD_RS_KERNEL_PATH", str(custom_dll))
    with_env = rs_mod._candidate_rust_dll_paths()
    assert with_env[0] == custom_dll
    assert with_env[1] == expected_overlay


def test_build_hot_bundle_packages_rust_dll_and_excludes_target_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """build_hot_bundle must ship workspace-patch Rust DLL + new routers/engines while excluding target/ & .env."""
    import tools.build_hot_bundle as bhb

    fake_dist = tmp_path / "frontend-dist"
    (fake_dist / "intro").mkdir(parents=True)
    (fake_dist / "index.html").write_text("<!doctype html><title>test</title>", encoding="utf-8")
    (fake_dist / "intro" / "video.mp4").write_bytes(b"fake-intro-media")
    monkeypatch.setattr(bhb, "FRONTEND_DIST", fake_dist)

    out_dir = tmp_path / "release"
    zip_path, manifest_path = bhb.build_hot_bundle(
        bundle_version="7.3.0-test",
        min_shell_version="7.2.0",
        release_tag="v7.3.0",
        repo_slug="Chain813/urban-planning-system",
        include_intro=False,
        notes="packaging unit test",
        out_dir=out_dir,
    )

    assert zip_path.is_file()
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["hotBundleBytes"] == zip_path.stat().st_size

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())

    assert "frontend-dist/index.html" in names
    assert "frontend-dist/intro/video.mp4" not in names
    assert "workspace-patch/native/rs_building_kernel/bin/rs_building_kernel.dll" in names
    assert "workspace-patch/desktop/backend/routers/nano_banana.py" in names
    assert "workspace-patch/src/engines/prompt_translator.py" in names

    # Must NEVER leak Cargo target/ caches or .env secrets
    assert not any(
        "/target/" in name or name.startswith("target/") or name.endswith("/target")
        for name in names
    )
    assert not any(Path(name).name in {".env", ".env.local"} for name in names)


def test_stage_standalone_workspace_copies_rust_bin_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stage_standalone_workspace must stage native/rs_building_kernel/bin/ while excluding target/ & .env."""
    import tools.build_desktop_release as bdr

    fake_repo = tmp_path / "repo"
    (fake_repo / "desktop" / "backend").mkdir(parents=True)
    (fake_repo / "desktop" / "__init__.py").write_text("", encoding="utf-8")
    (fake_repo / "desktop" / "backend" / "main.py").write_text("# main\n", encoding="utf-8")
    (fake_repo / "src").mkdir(parents=True)
    (fake_repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (fake_repo / "config").mkdir(parents=True)
    (fake_repo / "config" / "default.yaml").write_text("ok: true\n", encoding="utf-8")
    (fake_repo / "config" / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (fake_repo / "data" / "csv").mkdir(parents=True)
    (fake_repo / "static").mkdir(parents=True)
    (fake_repo / "native" / "rs_building_kernel" / "bin").mkdir(parents=True)
    (fake_repo / "native" / "rs_building_kernel" / "bin" / "rs_building_kernel.dll").write_bytes(b"MZ-fake-dll")
    (fake_repo / "native" / "rs_building_kernel" / "target" / "release").mkdir(parents=True)
    (fake_repo / "native" / "rs_building_kernel" / "target" / "release" / "rs_building_kernel.pdb").write_bytes(b"pdb")

    staged_ws = tmp_path / "bundled" / "workspace"
    monkeypatch.setattr(bdr, "REPO_ROOT", fake_repo)
    monkeypatch.setattr(bdr, "BUNDLED_WORKSPACE", staged_ws)

    bdr.stage_standalone_workspace()

    assert (staged_ws / "native" / "rs_building_kernel" / "bin" / "rs_building_kernel.dll").is_file()
    assert not (staged_ws / "native" / "rs_building_kernel" / "target").exists()
    assert not (staged_ws / "config" / ".env").exists()


