"""Comprehensive regression tests for UDES-01 (3-source building extraction, case-insensitive
DuckDB schema safety, legacy cache compatibility, height_estimated persistence across layers
and real MVT tiles) and UDES-05 (GBA HTTP Range streaming safety & accurate byte accounting).
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import struct
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
import geopandas as gpd
import numpy as np
from PIL import Image, TiffImagePlugin
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests
from shapely.geometry import Polygon, box

from desktop.backend.main import create_app
from src.core.building_schema import (
    deduplicate_dataframe_columns_case_insensitive,
    normalize_building_dataframe,
)
from src.core.spatial_engine_v2 import SpatialEngineV2
from src.engines.city62_buildings import extract_city62_for_bbox
from src.engines.gba_buildings import (
    InvalidRangeResponseError,
    RangeNotSupportedError,
    _HttpRangeFile,
    query_gba_buildings_for_bbox,
    save_gba_extraction,
)
from src.engines.rs_imagery_extractor import extract_buildings_from_imagery


# ═══════════════════════════════════════════════════════════════════════════════
# Pure-Python MVT (Mapbox Vector Tile v2.1) decoder for real .pbf verification
# ═══════════════════════════════════════════════════════════════════════════════


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    val = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _iter_pb_fields(buf: bytes):
    pos = 0
    end = len(buf)
    while pos < end:
        key, pos = _read_varint(buf, pos)
        field_no = key >> 3
        wire_type = key & 0x07
        if wire_type == 0:
            v, pos = _read_varint(buf, pos)
            yield field_no, wire_type, v
        elif wire_type == 1:
            v = buf[pos : pos + 8]
            pos += 8
            yield field_no, wire_type, v
        elif wire_type == 2:
            ln, pos = _read_varint(buf, pos)
            v = buf[pos : pos + ln]
            pos += ln
            yield field_no, wire_type, v
        elif wire_type == 5:
            v = buf[pos : pos + 4]
            pos += 4
            yield field_no, wire_type, v
        else:
            raise ValueError(f"Unsupported protobuf wire type: {wire_type}")


def _decode_mvt_value(raw: bytes) -> Any:
    for fno, wt, val in _iter_pb_fields(raw):
        if fno == 1 and wt == 2:
            return val.decode("utf-8")
        if fno == 2 and wt == 5:
            return struct.unpack("<f", val)[0]
        if fno == 3 and wt == 1:
            return struct.unpack("<d", val)[0]
        if fno == 4 and wt == 0:
            return val - (1 << 64) if val >= (1 << 63) else val
        if fno == 5 and wt == 0:
            return val
        if fno == 6 and wt == 0:
            return (val >> 1) ^ -(val & 1)
        if fno == 7 and wt == 0:
            return bool(val)
    return None


def _decode_mvt_layers(pbf_bytes: bytes) -> dict[str, list[dict[str, Any]]]:
    """Decode real Mapbox Vector Tile (.pbf) bytes into {layer_name: [feature_props, ...]}."""
    layers: dict[str, list[dict[str, Any]]] = {}
    for fno, wt, layer_bytes in _iter_pb_fields(pbf_bytes):
        if fno != 3 or wt != 2:
            continue
        name = ""
        keys: list[str] = []
        values: list[Any] = []
        raw_features: list[bytes] = []
        for lfno, lwt, lval in _iter_pb_fields(layer_bytes):
            if lfno == 1 and lwt == 2:
                name = lval.decode("utf-8")
            elif lfno == 2 and lwt == 2:
                raw_features.append(lval)
            elif lfno == 3 and lwt == 2:
                keys.append(lval.decode("utf-8"))
            elif lfno == 4 and lwt == 2:
                values.append(_decode_mvt_value(lval))
        feats: list[dict[str, Any]] = []
        for fbytes in raw_features:
            tags: list[int] = []
            for ffno, fwt, fval in _iter_pb_fields(fbytes):
                if ffno == 2 and fwt == 2:
                    p = 0
                    while p < len(fval):
                        tv, p = _read_varint(fval, p)
                        tags.append(tv)
                elif ffno == 2 and fwt == 0:
                    tags.append(fval)
            props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags) - 1, 2)}
            feats.append(props)
        layers[name] = feats
    return layers


def _lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 1 << z
    x = int((lon + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


# ═══════════════════════════════════════════════════════════════════════════════
# Synthetic data fixtures
# ═══════════════════════════════════════════════════════════════════════════════


def _write_geotiff_wgs84(path: Path, rgb: np.ndarray, *, origin_lon: float, origin_lat: float, deg_per_px: float) -> None:
    img = Image.fromarray(rgb)
    info = TiffImagePlugin.ImageFileDirectory_v2()
    info[33550] = (float(deg_per_px), float(deg_per_px), 0.0)
    info[33922] = (0.0, 0.0, 0.0, float(origin_lon), float(origin_lat), 0.0)
    info[34735] = (1, 1, 0, 2, 1024, 0, 1, 2, 2048, 0, 1, 4326)
    img.save(path, format="TIFF", tiffinfo=info)


def _start_gba_range_server(tile_name: str, raw_bytes: bytes) -> tuple[ThreadingHTTPServer, str]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_HEAD(self) -> None:
            if self.path.endswith(tile_name):
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(raw_bytes)))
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
                s_str, e_str = rng[6:].split("-", 1)
                start = int(s_str)
                end = int(e_str) if e_str else len(raw_bytes) - 1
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

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{port}"


def _build_synthetic_gba_parquet(tile_path: Path, rows: list[tuple[str, str, float, float, Polygon]]) -> bytes:
    bbox_type = pa.struct([
        ("xmin", pa.float64()),
        ("ymin", pa.float64()),
        ("xmax", pa.float64()),
        ("ymax", pa.float64()),
    ])
    schema = pa.schema([
        ("id", pa.string()),
        ("source", pa.string()),
        ("height", pa.float64()),
        ("var", pa.float64()),
        ("bbox", bbox_type),
        ("geometry", pa.binary()),
    ])
    tbl = pa.table(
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
    pq.write_table(tbl, tile_path)
    return tile_path.read_bytes()


def _close_engine(eng: SpatialEngineV2) -> None:
    for pid in list(eng._connections.keys()):
        conn = eng._connections.pop(pid, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _create_test_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, proj_id: str = "udes01_proj") -> SpatialEngineV2:
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path / "ud_data"))
    eng = SpatialEngineV2()
    eng.create_project(proj_id, "UDES-01 验收工程", city="长春", clone_default=False)
    bnd = tmp_path / f"{proj_id}_boundary.geojson"
    bnd.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"name": "研究红线"},
                "geometry": Polygon([
                    (125.328, 43.888),
                    (125.335, 43.888),
                    (125.335, 43.895),
                    (125.328, 43.895),
                ]).__geo_interface__,
            }],
        }),
        encoding="utf-8",
    )
    plot_path = tmp_path / f"{proj_id}_plots.geojson"
    plot_path.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"objectid": 1, "name": "核心地块A"},
                "geometry": Polygon([
                    (125.329, 43.889),
                    (125.334, 43.889),
                    (125.334, 43.894),
                    (125.329, 43.894),
                ]).__geo_interface__,
            }],
        }),
        encoding="utf-8",
    )
    eng.ingest_local_file("boundary", bnd, project_id=proj_id)
    eng.ingest_local_file("plots", plot_path, project_id=proj_id)
    return eng


# ═══════════════════════════════════════════════════════════════════════════════
# UDES-01 Tests: All 9 paths, real MVT tiles, persistence, provenance & legacy cache
# ═══════════════════════════════════════════════════════════════════════════════


def test_udes01_all_9_paths_and_real_mvt_height_estimated_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify all 9 paths ({GBA, City62, RS} x {export_only, surrounding, project}) succeed on
    DuckDB 2.0.1 with zero duplicate column errors, preserve GBA 12m/4F height_estimated=True in
    BOTH surrounding and project MVT tiles, keep measured stats clean, and survive project switch/reopen.
    """
    eng = _create_test_project(tmp_path, monkeypatch, "p_main")
    eng.create_project("p_other", "切换对照工程", city="沈阳", clone_default=False)

    # 1. Source A1: GBA 2025 (1 valid 22.4m building + 1 sentinel -999 -> 12m / 4F default fallback,
    #    plus 1 outside-redline building with sentinel -999 to verify surrounding layer tiles too)
    g_in_valid = box(125.330, 43.890, 125.331, 43.891)
    g_in_fallback = box(125.332, 43.891, 125.333, 43.892)
    g_out_fallback = box(125.336, 43.890, 125.337, 43.891)
    g_out_valid = box(125.336, 43.892, 125.337, 43.893)

    tile_name = "e125_n45_e130_n40.parquet"
    raw_pq = _build_synthetic_gba_parquet(
        tmp_path / tile_name,
        [
            ("gba_in_ok", "osm", 22.4, 9.0, g_in_valid),
            ("gba_in_fb", "ms", -999.0, 0.0, g_in_fallback),
            ("gba_out_fb", "ms", -999.0, 0.0, g_out_fallback),
            ("gba_out_ok", "osm", 35.2, 4.0, g_out_valid),
        ],
    )
    server, base_url = _start_gba_range_server(tile_name, raw_pq)
    try:
        gba_res = query_gba_buildings_for_bbox(
            (125.327, 43.887, 125.338, 43.895),
            base_url=base_url,
            floor_height_m=3.2,
        )
    finally:
        server.shutdown()
        server.server_close()

    # Honest GBA summary: only the 2 valid heights (22.4, 35.2) contribute to mean_height_m = 28.8!
    assert gba_res["summary"]["building_count"] == 4
    assert gba_res["summary"]["valid_height_count"] == 2
    assert gba_res["summary"]["estimated_height_count"] == 2
    assert gba_res["summary"]["mean_height_m"] == 28.8
    assert gba_res["summary"]["max_height_m"] == 35.2
    for ft in gba_res["geojson"]["features"]:
        prop_keys = list(ft["properties"].keys())
        assert len(prop_keys) == len({k.lower() for k in prop_keys}), f"Case collision in GBA properties: {prop_keys}"
        assert "Floor" not in ft["properties"] and "Height" not in ft["properties"]
    gba_path = save_gba_extraction(gba_res, tag="p_main", download_root=tmp_path)
    assert gba_path.is_file()  # Path 1: GBA x export_only

    # 2. Source A2: City62 (1 valid Floor=6 + 1 sentinel Floor=-999 + 1 outside Floor=10)
    c62_dir = tmp_path / "city62_src"
    (c62_dir / "长春建筑数据").mkdir(parents=True)
    gpd.GeoDataFrame(
        {"Floor": [6, -999, 10]},
        geometry=[g_in_valid, g_in_fallback, g_out_valid],
        crs="EPSG:4326",
    ).to_file(c62_dir / "长春建筑数据" / "长春.shp")
    c62_res = extract_city62_for_bbox(
        ["长春"],
        bbox=(125.327, 43.887, 125.338, 43.895),
        source_dir=c62_dir,
        download_root=tmp_path,
        include_geojson=True,
    )
    assert c62_res["summary"]["building_count"] == 3
    assert c62_res["summary"]["valid_floor_count"] == 2
    assert c62_res["summary"]["estimated_height_count"] == 1
    assert c62_res["summary"]["mean_floor"] == 8.0  # (6 + 10) / 2, excluding -999 default!
    for ft in c62_res["geojson"]["features"]:
        prop_keys = list(ft["properties"].keys())
        assert len(prop_keys) == len({k.lower() for k in prop_keys})
    c62_path = Path(c62_res["output_path"])
    assert c62_path.is_file()  # Path 2: City62 x export_only

    # 3. Source C: RS Imagery (synthetic GeoTIFF)
    rgb = np.full((128, 128, 3), 120, dtype=np.uint8)
    rgb[32:44, 46:72] = [25, 28, 30]
    rgb[44:66, 46:72] = [235, 232, 226]
    tif_path = tmp_path / "mini_rs.tif"
    _write_geotiff_wgs84(tif_path, rgb, origin_lon=125.330, origin_lat=43.893, deg_per_px=0.00001)
    rs_res = extract_buildings_from_imagery(
        tif_path,
        method="mbi",
        sun_altitude_deg=45.0,
        sun_azimuth_deg=180.0,
        fuse_gba_prior=False,
        download_root=tmp_path,
    )
    assert rs_res["summary"]["building_count"] >= 1
    for ft in rs_res["geojson"]["features"]:
        prop_keys = list(ft["properties"].keys())
        assert len(prop_keys) == len({k.lower() for k in prop_keys})
    rs_path = Path(rs_res["output_path"])
    assert rs_path.is_file()  # Path 3: RS x export_only

    # Test all 6 write combinations ({GBA, City62, RS} x {surrounding, project})
    for src_label, src_file in [("city62_local", c62_path), ("rs_imagery_mbi", rs_path), ("gba_2025", gba_path)]:
        v0 = eng.get_project_version("p_main")
        ctx_meta = eng.enrich_osm_context_buildings(
            src_file,
            source_label=src_label,
            data_year="2025",
            snapshot_date="2025",
            project_id="p_main",
        )
        assert ctx_meta["project_version"] > v0
        assert ctx_meta["context_counts"]["buildings"] >= 1

        v1 = eng.get_project_version("p_main")
        ing_res = eng.ingest_local_file("buildings", src_file, project_id="p_main")
        assert ing_res["project_version"] > v1
        assert ing_res["feature_count"] >= 1

    # Now verify GBA 12m/4F height_estimated=True in BOTH project-only MVT AND fused MVT!
    # First: project-only (no OSM context) -> include_osm_context=False
    tx, ty = _lonlat_to_tile(125.3325, 43.8915, 14)
    pbf_proj_only = eng.get_mvt_tile("buildings", 14, tx, ty, project_id="p_main", include_osm_context=False)
    assert len(pbf_proj_only) > 0
    proj_feats = _decode_mvt_layers(pbf_proj_only)["buildings"]
    assert len(proj_feats) == 4
    fb_proj = [f for f in proj_feats if abs(float(f["height_m"]) - 12.0) < 0.01]
    ok_proj = [f for f in proj_feats if abs(float(f["height_m"]) - 22.4) < 0.01]
    assert len(fb_proj) == 2
    assert len(ok_proj) == 1
    for fb in fb_proj:
        assert fb["floor"] == 4.0
        assert fb["height_estimated"] is True
        assert fb["floor_estimated"] is True
        assert fb["height_method"] == "default_fallback"
        assert fb["height_source"] == "gba_2025"
        assert fb["data_source"] == "user"
    assert ok_proj[0]["height_estimated"] is False
    assert ok_proj[0]["floor_estimated"] is True
    assert ok_proj[0]["height_method"] == "gba_2025_lod1"

    # Second: fused MVT (include_osm_context=True) -> project rows STILL keep height_estimated=True!
    pbf_fused = eng.get_mvt_tile("buildings", 14, tx, ty, project_id="p_main", include_osm_context=True)
    fused_feats = _decode_mvt_layers(pbf_fused)["buildings"]
    fb_fused = [f for f in fused_feats if abs(float(f["height_m"]) - 12.0) < 0.01]
    assert len(fb_fused) >= 1
    assert all(f["height_estimated"] is True for f in fb_fused)
    assert all(f["height_method"] == "default_fallback" for f in fb_fused)

    # Verify surrounding-only layer (clear project buildings, keep osm_context_buildings)
    eng.clear_osm_context(project_id="p_main")
    conn = eng._get_connection("p_main")
    conn.execute("DELETE FROM buildings")
    (eng._parquet_dir("p_main") / "buildings.parquet").unlink(missing_ok=True)
    eng.enrich_osm_context_buildings(gba_path, source_label="gba_2025", data_year="2025", snapshot_date="2025", project_id="p_main")
    pbf_ctx = eng.get_mvt_tile("buildings", 14, tx, ty, project_id="p_main", include_osm_context=True)
    ctx_feats = _decode_mvt_layers(pbf_ctx)["buildings"]
    assert len(ctx_feats) == 4
    fb_ctx = [f for f in ctx_feats if abs(float(f["height_m"]) - 12.0) < 0.01]
    assert len(fb_ctx) == 2
    assert all(f["height_estimated"] is True and f["data_source"] == "osm_context" for f in fb_ctx)

    # Re-ingest GBA to project layer, verify honest measured stats (never mixing 12m defaults!)
    eng.ingest_local_file("buildings", gba_path, project_id="p_main")
    dv = eng.get_datav_payload("p_main")
    assert dv["building_count"] == 4
    assert dv["height_samples"] == 2
    assert dv["floor_samples"] == 0
    assert dv["estimated_height_count"] == 2
    assert dv["derived_floor_count"] == 2
    assert dv["missing_height_count"] == 2
    assert dv["avg_height"] == 28.8
    assert dv["max_height"] == 35.2

    # Plot observations for 核心地块A (contains g_in_valid=22.4m and g_in_fallback=12.0m/estimated)
    obs = eng.get_diagnostic_plots("p_main")
    assert len(obs) == 1
    assert obs[0]["bldg_count"] == 2
    assert obs[0]["height_samples"] == 1
    assert obs[0]["existing_height_m"] == pytest.approx(22.4, abs=0.05)
    assert obs[0]["floor_samples"] == 0
    assert obs[0]["avg_floor"] is None
    assert obs[0]["far"] is None

    # Switch projects + reopen brand-new SpatialEngineV2 instance -> verify full DB persistence!
    from src.core.runtime_adapter import get_active_project_id, set_active_project_id

    prev_proj_id = get_active_project_id()
    try:
        eng.switch_project("p_other")
        eng.switch_project("p_main")
        _close_engine(eng)

        eng2 = SpatialEngineV2()
        try:
            pbf_reopened = eng2.get_mvt_tile("buildings", 14, tx, ty, project_id="p_main", include_osm_context=False)
            reopened_feats = _decode_mvt_layers(pbf_reopened)["buildings"]
            fb_reopened = [f for f in reopened_feats if abs(float(f["height_m"]) - 12.0) < 0.01]
            assert len(fb_reopened) == 2
            assert all(f["height_estimated"] is True and f["height_method"] == "default_fallback" for f in fb_reopened)
            dv2 = eng2.get_datav_payload("p_main")
            assert dv2["height_samples"] == 2 and dv2["avg_height"] == 28.8
        finally:
            _close_engine(eng2)
    finally:
        set_active_project_id(prev_proj_id, clear_cache=True)


def test_udes01_user_measured_precedence_no_duplication_and_focus_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User measured buildings take precedence over surrounding imports without duplication,
    and focus-plot vs full-map counts stay accurate.
    """
    eng = _create_test_project(tmp_path, monkeypatch, "p_prec")

    # Domain 1: 1 measured building inside 核心地块A (height=18.5m, floor=6)
    g_user = box(125.330, 43.890, 125.331, 43.891)
    user_geo = tmp_path / "user_measured.geojson"
    user_geo.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"floor": 6, "height_m": 18.5},
                "geometry": g_user.__geo_interface__,
            }],
        }),
        encoding="utf-8",
    )
    eng.ingest_local_file("buildings", user_geo, project_id="p_prec")

    # Domain 2: 1 overlapping inside redline + 2 outside redline (1 valid, 1 default fallback)
    g_overlap = box(125.3302, 43.8902, 125.3312, 43.8912)
    g_out1 = box(125.336, 43.890, 125.337, 43.891)
    g_out2 = box(125.336, 43.892, 125.337, 43.893)
    ctx_geo = tmp_path / "ctx_gba.geojson"
    ctx_geo.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"height_m": 99.0, "floor": 30, "height_estimated": False, "height_method": "gba_2025_lod1"}, "geometry": g_overlap.__geo_interface__},
                {"type": "Feature", "properties": {"height_m": 28.0, "floor": 9, "height_estimated": False, "height_method": "gba_2025_lod1"}, "geometry": g_out1.__geo_interface__},
                {"type": "Feature", "properties": {"height_m": 12.0, "floor": 4, "height_estimated": True, "height_method": "default_fallback"}, "geometry": g_out2.__geo_interface__},
            ],
        }),
        encoding="utf-8",
    )
    meta = eng.enrich_osm_context_buildings(ctx_geo, source_label="gba_2025", project_id="p_prec")
    assert meta["fused_counts"]["buildings"]["user"] == 1
    assert meta["fused_counts"]["buildings"]["osm_context"] == 2

    conn = eng._get_connection("p_prec")
    # Domain 1 user building completely untouched
    d1 = conn.execute("SELECT height_m, floor, source_height, source_floor, height_estimated FROM buildings").fetchall()
    assert d1 == [(18.5, 6.0, 18.5, 6.0, False)]

    # Domain 3 has 1 user + 2 outside context (overlapping inside-redline building excluded!)
    fused = conn.execute(
        "SELECT data_source, height_m, height_estimated FROM fused_mvt_buildings ORDER BY data_source, height_m"
    ).fetchall()
    assert fused == [
        ("osm_context", 12.0, True),
        ("osm_context", 28.0, False),
        ("user", 18.5, False),
    ]

    # Focus plot count (1 building inside 核心地块A) vs full-map scene count (3 total with context)
    scene_all = eng.get_white_model_scene(project_id="p_prec", scope="all", context_pad_ratio=1.5, include_osm_context=True)
    assert len(scene_all["plots"]) == 1
    assert scene_all["plots"][0]["bldg_count"] == 1
    assert len(scene_all["buildings"]) == 3
    _close_engine(eng)


def test_udes01_legacy_cache_and_geojson_duplicate_floor_and_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Legacy files and City62 Parquet caches containing both `floor` and `Floor` (equal, partial-null,
    and conflicting valid values) must resolve deterministically, warn on conflicts, never silently
    drop non-null values, and write cleanly to BOTH project and surrounding DuckDB layers.
    """
    eng = _create_test_project(tmp_path, monkeypatch, "p_legacy")

    g1 = box(125.330, 43.890, 125.331, 43.891)
    g2 = box(125.3315, 43.890, 125.3325, 43.891)
    g3 = box(125.333, 43.890, 125.334, 43.891)
    g4 = box(125.336, 43.890, 125.337, 43.891)

    # Row 0: equal floor=6, Floor=6 -> 6 (no conflict)
    # Row 1: floor=None, Floor=9 -> rescues 9 (never drops non-null!)
    # Row 2: floor=-999 (sentinel), Floor=7 -> rescues 7 (valid beats invalid!)
    # Row 3: floor=4, Floor=11 (conflicting valid!) -> deterministic winner floor=4 + warning logged!
    legacy_gdf = gpd.GeoDataFrame(
        {
            "bldg_id": [1, 2, 3, 4],
            "floor": [6, None, -999, 4],
            "Floor": [6, 9, 7, 11],
            "height_m": [19.2, None, 22.4, 12.8],
            "Height": [19.2, 28.8, 22.4, 35.2],
            "height_estimated": [False, False, False, False],
            "height_method": ["city62_floor", "city62_floor", "city62_floor", "city62_floor"],
            "data_source": ["city62_local"] * 4,
            "data_year": ["2018-2020"] * 4,
        },
        geometry=[g1, g2, g3, g4],
        crs="EPSG:4326",
    )

    # 1. Direct schema normalizer check
    with caplog.at_level("WARNING", logger="ultimateDESIGN.building_schema"):
        norm_gdf, report = normalize_building_dataframe(legacy_gdf)
    assert len(norm_gdf.columns) == len({c.lower() for c in norm_gdf.columns})
    assert "Floor" not in norm_gdf.columns and "Height" not in norm_gdf.columns
    assert list(norm_gdf["floor"]) == [6.0, 9.0, 7.0, 4.0]
    assert list(norm_gdf["height_m"]) == [19.2, 28.8, 22.4, 12.8]
    assert report["conflict_count"] == 2  # 1 floor conflict + 1 height conflict on row 3
    assert len(report["warnings"]) == 2
    assert any("floor" in w.lower() for w in report["warnings"])

    # 2. Legacy City62 Parquet cache on disk (pre-fix cache with both floor/Floor & height_m/Height)
    cache_dir = tmp_path / "city62_parquet"
    cache_dir.mkdir(parents=True)
    legacy_pq = cache_dir / "长春.parquet"
    legacy_gdf.to_parquet(legacy_pq, index=False)
    (cache_dir / "长春.meta.json").write_text(
        json.dumps({
            "city": "长春",
            "parquet_path": str(legacy_pq),
            "parquet_size_bytes": legacy_pq.stat().st_size,
            "feature_count": 4,
            "mean_floor": 6.5,
            "bbox": [125.330, 43.890, 125.337, 43.891],
        }),
        encoding="utf-8",
    )
    ext = extract_city62_for_bbox(
        ["长春"],
        bbox=(125.329, 43.889, 125.338, 43.892),
        source_dir=tmp_path / "nonexistent_src",
        download_root=tmp_path,
        include_geojson=True,
    )
    assert ext["summary"]["building_count"] == 4
    assert ext["summary"]["normalization_conflict_count"] >= 1
    assert len(ext["summary"]["normalization_warnings"]) >= 1
    ext_floors = [f["properties"]["floor"] for f in ext["geojson"]["features"]]
    assert ext_floors == [6.0, 9.0, 7.0, 4.0]

    # 3. Raw legacy GeoJSON with both `floor` and `Floor` written directly to BOTH surrounding & project
    legacy_geo = tmp_path / "legacy_dup.geojson"
    legacy_gdf.to_file(legacy_geo, driver="GeoJSON")

    ctx_meta = eng.enrich_osm_context_buildings(legacy_geo, source_label="legacy_cache", project_id="p_legacy")
    assert ctx_meta["context_counts"]["buildings"] == 4
    assert ctx_meta["normalization_conflict_count"] >= 1

    ing = eng.ingest_local_file("buildings", legacy_geo, project_id="p_legacy")
    assert ing["feature_count"] == 4
    conn = eng._get_connection("p_legacy")
    stored_floors = [r[0] for r in conn.execute("SELECT floor FROM buildings ORDER BY bldg_id").fetchall()]
    assert stored_floors == [6.0, 9.0, 7.0, 4.0]
    # Non-building generic case-collision dedup safety check
    dup_generic = gpd.GeoDataFrame({"Name": ["a", None], "name": [None, "b"]}, geometry=[g1, g2], crs="EPSG:4326")
    dedup_g, rep_g = deduplicate_dataframe_columns_case_insensitive(dup_generic)
    assert list(dedup_g["name"]) == ["a", "b"]
    assert rep_g["conflict_count"] == 0
    _close_engine(eng)


def test_udes01_fastapi_building_extract_routes_all_sources_and_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end FastAPI route verification for GBA, City62, and RS imagery across target modes."""
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path / "ud_data"))
    token = "udes01-route-token"
    monkeypatch.setenv("UD_SESSION_TOKEN", token)
    headers = {"X-UD-Token": token}

    # Reset singleton so it binds to tmp_path UD_USER_DATA_DIR
    import src.core.spatial_engine_v2 as sev2
    from src.core.runtime_adapter import get_active_project_id, set_active_project_id

    prev_proj_id = get_active_project_id()
    if sev2._ENGINE_SINGLETON is not None:
        _close_engine(sev2._ENGINE_SINGLETON)
        sev2._ENGINE_SINGLETON = None

    eng = sev2.get_spatial_engine_v2()
    eng.create_project("api_p1", "API测试", city="长春", clone_default=False)
    eng.switch_project("api_p1")
    bnd = tmp_path / "bnd.geojson"
    bnd.write_text(
        json.dumps({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"name": "红线"},
                "geometry": Polygon([(125.329, 43.889), (125.334, 43.889), (125.334, 43.894), (125.329, 43.894)]).__geo_interface__,
            }],
        }),
        encoding="utf-8",
    )
    eng.ingest_local_file("boundary", bnd, project_id="api_p1")

    # Setup mock local GBA server and monkeypatch GBA_BASE_URL
    tile_name = "e125_n45_e130_n40.parquet"
    raw_pq = _build_synthetic_gba_parquet(
        tmp_path / tile_name,
        [
            ("a1", "osm", 25.6, 6.0, box(125.330, 43.890, 125.331, 43.891)),
            ("a2", "ms", -999.0, 0.0, box(125.332, 43.891, 125.333, 43.892)),
        ],
    )
    server, base_url = _start_gba_range_server(tile_name, raw_pq)
    import src.engines.gba_buildings as gba_mod

    monkeypatch.setattr(gba_mod, "GBA_BASE_URL", base_url)
    # Also ensure default kwarg in query_gba_buildings_for_bbox uses the mock server
    orig_query = gba_mod.query_gba_buildings_for_bbox

    def _patched_query(bbox, **kwargs):
        kwargs.setdefault("base_url", base_url)
        return orig_query(bbox, **kwargs)

    monkeypatch.setattr(gba_mod, "query_gba_buildings_for_bbox", _patched_query)

    # Setup City62 source
    c62_dir = tmp_path / "c62_api"
    (c62_dir / "长春建筑数据").mkdir(parents=True)
    gpd.GeoDataFrame(
        {"Floor": [5, 8]},
        geometry=[box(125.330, 43.890, 125.331, 43.891), box(125.332, 43.891, 125.333, 43.892)],
        crs="EPSG:4326",
    ).to_file(c62_dir / "长春建筑数据" / "长春.shp")

    # Setup RS GeoTIFF
    rgb = np.full((128, 128, 3), 120, dtype=np.uint8)
    rgb[32:44, 46:72] = [25, 28, 30]
    rgb[44:66, 46:72] = [235, 232, 226]
    tif_path = tmp_path / "api_rs.tif"
    _write_geotiff_wgs84(tif_path, rgb, origin_lon=125.330, origin_lat=43.893, deg_per_px=0.00001)

    app = create_app()
    client = TestClient(app)

    def _wait_job(job_id: str) -> dict[str, Any]:
        for _ in range(80):
            jr = client.get(f"/api/v1/system/jobs/{job_id}", headers=headers).json()
            job = jr.get("job") or jr
            if job.get("status") in ("succeeded", "failed", "cancelled"):
                return job
            time.sleep(0.1)
        raise TimeoutError(f"Job {job_id} did not finish")

    try:
        for mode in ("export_only", "osm_context_enrich", "project_buildings"):
            r_gba = client.post(
                "/api/v1/building-extract/gba/extract",
                headers=headers,
                json={"target_mode": mode, "buffer_m": 0, "download_root": str(tmp_path)},
            )
            assert r_gba.status_code == 200
            j_gba = _wait_job(r_gba.json()["job_id"])
            assert j_gba["status"] == "succeeded", f"GBA {mode} failed: {j_gba}"
            assert j_gba["result"]["imported"] is (mode != "export_only")

            r_c62 = client.post(
                "/api/v1/building-extract/city62/import",
                headers=headers,
                json={
                    "cities": ["长春"],
                    "source_dir": str(c62_dir),
                    "target_mode": mode,
                    "buffer_m": 0,
                    "download_root": str(tmp_path),
                },
            )
            assert r_c62.status_code == 200
            j_c62 = _wait_job(r_c62.json()["job_id"])
            assert j_c62["status"] == "succeeded", f"City62 {mode} failed: {j_c62}"
            assert j_c62["result"]["imported"] is (mode != "export_only")

            r_rs = client.post(
                "/api/v1/building-extract/imagery/extract",
                headers=headers,
                json={
                    "image_path": str(tif_path),
                    "method": "mbi",
                    "sun_altitude_deg": 45.0,
                    "sun_azimuth_deg": 180.0,
                    "fuse_gba_prior": False,
                    "target_mode": mode,
                    "download_root": str(tmp_path),
                },
            )
            assert r_rs.status_code == 200
            j_rs = _wait_job(r_rs.json()["job_id"])
            assert j_rs["status"] == "succeeded", f"RS {mode} failed: {j_rs}"
            assert j_rs["result"]["imported"] is (mode != "export_only")
    finally:
        server.shutdown()
        server.server_close()
        if sev2._ENGINE_SINGLETON is not None:
            _close_engine(sev2._ENGINE_SINGLETON)
            sev2._ENGINE_SINGLETON = None
        set_active_project_id(prev_proj_id, clear_cache=True)


# ═══════════════════════════════════════════════════════════════════════════════
# UDES-05 Tests: GBA HTTP Range streaming safety, validation & byte accounting
# ═══════════════════════════════════════════════════════════════════════════════


def test_udes05_compliant_206_exact_byte_accounting() -> None:
    """Compliant 206 Range responses (both HEAD+206 and HEAD-405 fallback 0-0+206) track exact wire bytes."""
    payload = bytes(range(256)) * 1024  # 256 KiB
    sent_bytes = {"total": 0}
    head_status = {"code": 200}

    class _CompliantHandler(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def do_HEAD(self) -> None:
            self.send_response(head_status["code"])
            if head_status["code"] == 200:
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self) -> None:
            rng = self.headers.get("Range", "")
            assert rng.startswith("bytes=")
            s_str, e_str = rng[6:].split("-", 1)
            s, e = int(s_str), int(e_str)
            chunk = payload[s : e + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            sent_bytes["total"] += len(chunk)
            self.wfile.write(chunk)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _CompliantHandler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/tile.parquet"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with requests.Session() as sess:
            # Case A: HEAD 200 -> read 16 bytes -> exact 16 B transferred and accounted
            hf = _HttpRangeFile(url, session=sess)
            assert hf.size == len(payload)
            assert hf.bytes_fetched == 0
            buf = bytearray(16)
            got = hf.readinto(buf)
            assert got == 16
            assert bytes(buf) == payload[:16]
            assert hf.bytes_fetched == 16
            assert sent_bytes["total"] == 16

            # Case B: HEAD 405 -> fallback 1-byte Range GET -> read 16 bytes -> exact 1 + 16 = 17 B
            sent_bytes["total"] = 0
            head_status["code"] = 405
            hf2 = _HttpRangeFile(url, session=sess)
            assert hf2.size == len(payload)
            assert hf2.bytes_fetched == 1
            buf2 = bytearray(16)
            got2 = hf2.readinto(buf2)
            assert got2 == 16
            assert hf2.bytes_fetched == 17
            assert sent_bytes["total"] == 17
    finally:
        srv.shutdown()
        srv.server_close()


def test_udes05_rogue_200_rejected_without_buffering_full_tile() -> None:
    """When server ignores Range and responds HTTP 200, client MUST reject immediately without
    buffering the whole tile, must NOT retry, and must keep bytes_fetched == 0.
    """
    big_chunk = b"X" * 65536
    total_chunks = 64  # 4 MiB total if fully sent
    stats = {"get_calls": 0, "chunks_sent": 0, "mode": "probe_200"}

    class _Rogue200Handler(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def do_HEAD(self) -> None:
            if stats["mode"] == "probe_200":
                self.send_response(405)
                self.end_headers()
            elif stats["mode"] == "accept_none":
                self.send_response(200)
                self.send_header("Accept-Ranges", "none")
                self.send_header("Content-Length", str(len(big_chunk) * total_chunks))
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(big_chunk) * total_chunks))
                self.end_headers()

        def do_GET(self) -> None:
            stats["get_calls"] += 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(big_chunk) * total_chunks))
            self.end_headers()
            for _ in range(total_chunks):
                try:
                    self.wfile.write(big_chunk)
                    self.wfile.flush()
                    stats["chunks_sent"] += 1
                    time.sleep(0.005)
                except OSError:
                    break

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Rogue200Handler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/tile.parquet"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with requests.Session() as sess:
            # 1. Rogue 200 during probe
            with pytest.raises(RangeNotSupportedError):
                _HttpRangeFile(url, session=sess, max_retries=3)
            assert stats["get_calls"] == 1  # No retry on non-retryable 200!
            assert stats["chunks_sent"] < total_chunks  # Aborted before full 4 MiB transfer!

            # 2. HEAD Accept-Ranges: none rejected immediately
            stats["mode"] = "accept_none"
            stats["get_calls"] = 0
            with pytest.raises(RangeNotSupportedError):
                _HttpRangeFile(url, session=sess, max_retries=3)
            assert stats["get_calls"] == 0

            # 3. HEAD 200 succeeds, then readinto gets rogue 200 at pos=0 -> rejected immediately!
            stats["mode"] = "read_200"
            stats["get_calls"] = 0
            stats["chunks_sent"] = 0
            hf = _HttpRangeFile(url, session=sess, max_retries=3)
            buf = bytearray(16)
            with pytest.raises(RangeNotSupportedError):
                hf.readinto(buf)
            assert stats["get_calls"] == 1
            assert hf.bytes_fetched == 0
            assert stats["chunks_sent"] < total_chunks
    finally:
        srv.shutdown()
        srv.server_close()


def test_udes05_bad_content_range_mismatched_length_and_overlong_206() -> None:
    """Validate strict rejection of bad Content-Range, wrong Content-Length, and over-long 206 bodies."""
    scenario = {"kind": "bad_cr_range"}
    calls = {"n": 0}
    total_size = 4096

    class _BadRangeHandler(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(total_size))
            self.end_headers()

        def do_GET(self) -> None:
            calls["n"] += 1
            kind = scenario["kind"]
            self.send_response(206)
            if kind == "bad_cr_range":
                # Client requested 100-115, server lies with 0-15
                self.send_header("Content-Range", f"bytes 0-15/{total_size}")
                self.send_header("Content-Length", "16")
                self.end_headers()
                self.wfile.write(b"0" * 16)
            elif kind == "bad_cr_total":
                self.send_header("Content-Range", "bytes 0-15/99999")
                self.send_header("Content-Length", "16")
                self.end_headers()
                self.wfile.write(b"0" * 16)
            elif kind == "missing_cr":
                self.send_header("Content-Length", "16")
                self.end_headers()
                self.wfile.write(b"0" * 16)
            elif kind == "bad_cl":
                self.send_header("Content-Range", f"bytes 0-15/{total_size}")
                self.send_header("Content-Length", "32")
                self.end_headers()
                self.wfile.write(b"0" * 32)
            elif kind == "overlong_stream":
                # No Content-Length, server blasts 256 KiB when 16 B requested
                self.send_header("Content-Range", f"bytes 0-15/{total_size}")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(b"Z" * 262144)
                except OSError:
                    pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _BadRangeHandler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/tile.parquet"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with requests.Session() as sess:
            for kind, offset in [
                ("bad_cr_range", 100),
                ("bad_cr_total", 0),
                ("missing_cr", 0),
                ("bad_cl", 0),
                ("overlong_stream", 0),
            ]:
                scenario["kind"] = kind
                calls["n"] = 0
                hf = _HttpRangeFile(url, session=sess, max_retries=3)
                hf.seek(offset)
                with pytest.raises(InvalidRangeResponseError):
                    hf.readinto(bytearray(16))
                assert calls["n"] == 1, f"{kind} must fail fast without retrying"
                if kind == "overlong_stream":
                    # Must have stopped after reading at most 17 bytes (16 + 1 sentinel)!
                    assert 17 <= hf.bytes_fetched <= 32
    finally:
        srv.shutdown()
        srv.server_close()


def test_udes05_truncated_stream_finite_retries_and_cancellation() -> None:
    """Verify truncated 206 streams retry finitely, account exact wire bytes, and honor cancellation."""
    payload = b"0123456789ABCDEF" * 1024  # 16 KiB
    mode = {"kind": "truncate_once", "calls": 0}

    class _FlakyHandler(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self) -> None:
            mode["calls"] += 1
            rng = self.headers.get("Range", "bytes=0-15")
            s_str, e_str = rng[6:].split("-", 1)
            s, e = int(s_str), int(e_str)
            chunk = payload[s : e + 1]
            kind = mode["kind"]
            if kind == "always_503":
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if kind == "truncate_always" or (kind == "truncate_once" and mode["calls"] == 1):
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(chunk[:5])
                self.wfile.flush()
                return
            if kind == "slow_stream":
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                for i in range(0, len(chunk), 1024):
                    try:
                        self.wfile.write(chunk[i : i + 1024])
                        self.wfile.flush()
                        time.sleep(0.02)
                    except OSError:
                        break
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FlakyHandler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/tile.parquet"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with requests.Session() as sess:
            # 1. Truncated on attempt 1 (5 B) -> succeeds on attempt 2 (16 B) -> exact 21 B accounted
            mode.update(kind="truncate_once", calls=0)
            hf = _HttpRangeFile(url, session=sess, max_retries=2)
            buf = bytearray(16)
            got = hf.readinto(buf)
            assert got == 16
            assert bytes(buf) == payload[:16]
            assert mode["calls"] == 2
            assert hf.bytes_fetched == 21

            # 2. Always truncated -> fails after finite max_retries=2 with exact 10 B accounted
            mode.update(kind="truncate_always", calls=0)
            hf2 = _HttpRangeFile(url, session=sess, max_retries=2)
            with pytest.raises(RuntimeError, match="已重试 2 次"):
                hf2.readinto(bytearray(16))
            assert mode["calls"] == 2
            assert hf2.bytes_fetched == 10

            # 3. Always 503 -> finite retries = 2
            mode.update(kind="always_503", calls=0)
            hf3 = _HttpRangeFile(url, session=sess, max_retries=2)
            with pytest.raises(RuntimeError, match="已重试 2 次"):
                hf3.readinto(bytearray(16))
            assert mode["calls"] == 2

            # 4. Mid-stream cancellation raises JobCancelledError immediately without retrying
            class JobCancelledError(Exception):
                pass

            mode.update(kind="slow_stream", calls=0)
            checks = {"n": 0}

            def _cancel_mid_stream() -> None:
                checks["n"] += 1
                if checks["n"] >= 5:
                    raise JobCancelledError("cancelled by user")

            hf4 = _HttpRangeFile(url, session=sess, max_retries=3, check_cancelled=_cancel_mid_stream)
            with pytest.raises(JobCancelledError):
                hf4.readinto(bytearray(len(payload)))
            assert mode["calls"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
