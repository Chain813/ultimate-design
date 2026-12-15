"""UDES-03 regression suite: DXF encoding unity (AC1021 UTF-8 & legacy AC1015 GBK),
removal of silent 800/600/400 truncation, structured export receipts, and green-space classification."""
from __future__ import annotations

import json
from pathlib import Path
from threading import RLock

import duckdb
import geopandas as gpd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Polygon

from desktop.backend.delivery_artifacts import _dxf_metadata
from desktop.backend.routers import delivery_skills as routes
from src.core import spatial_engine_v2 as spatial_mod
from src.core.runtime_adapter import bind_project
from src.utils.vector_exporter import (
    VectorExporter,
    classify_landuse_green_space,
    filter_green_space_gdf,
    read_dxf_with_declared_encoding,
)


def _count_lwpolylines_by_layer(decoded_text: str) -> dict[str, int]:
    lines = decoded_text.splitlines()
    counts: dict[str, int] = {}
    for i in range(0, len(lines) - 3, 2):
        if lines[i] == "0" and lines[i + 1] == "LWPOLYLINE" and lines[i + 2] == "8":
            lyr = lines[i + 3]
            counts[lyr] = counts.get(lyr, 0) + 1
    return counts


def _make_dxf_client(tmp_path: Path, monkeypatch):
    root = tmp_path / "projects"
    (root / "dxf-qa").mkdir(parents=True)
    (root / "registry.json").write_text(
        json.dumps({"active_project_id": "dxf-qa", "projects": {"dxf-qa": {"project_id": "dxf-qa"}}}),
        encoding="utf-8",
    )
    db = duckdb.connect(":memory:", config={"autoinstall_known_extensions": "false"})
    db.execute("LOAD spatial")
    eng = spatial_mod.SpatialEngineV2.__new__(spatial_mod.SpatialEngineV2)
    eng.projects_root = root
    eng._lock = RLock()
    eng._get_connection = lambda _: db
    eng.ensure_project_initialized = lambda _: None
    eng._get_project_lock = lambda _: RLock()
    eng.load_stage_bus_flat = lambda *a: {}
    eng.generate_parametric_massing_geojson = lambda: {}
    eng.get_fused_plots_geojson = lambda: {}
    eng._ensure_empty_schema(db, tmp_path)

    monkeypatch.setattr(spatial_mod, "get_spatial_engine_v2", lambda: eng)
    monkeypatch.setattr(routes, "get_writable_output_dir", lambda: tmp_path / "exports")

    app = FastAPI()

    @app.middleware("http")
    async def bind(req, call_next):
        with bind_project("dxf-qa"):
            return await call_next(req)

    app.include_router(routes.router)
    return app, db, eng


def test_dxf_ac1021_utf8_preserves_common_and_rare_chinese_and_metric_scale(tmp_path):
    # ~100m x 100m polygon near Changchun (EPSG:32651)
    poly = Polygon([(125.3300, 43.8900), (125.33124, 43.8900), (125.33124, 43.89090), (125.3300, 43.89090)])
    bmp_rare_label = "长春红旗街历史文化街区·镕基广场·喆园·100㎡"
    gdf = gpd.GeoDataFrame([{"geometry": poly, "name": bmp_rare_label}], crs="EPSG:4326")
    out_path = tmp_path / "ac1021_rare.dxf"

    exporter = VectorExporter()
    exporter.export_to_dxf({"01_BOUNDARY": gdf}, str(out_path), to_metric=True, target_crs="EPSG:32651")

    ver, cp, codec, decoded = read_dxf_with_declared_encoding(out_path)
    assert ver == "AC1021"
    assert cp == "UTF-8"
    assert codec == "utf-8"
    assert "$INSUNITS\n70\n6\n" in decoded
    assert bmp_rare_label in decoded
    assert exporter.last_export_report["replaced_char_count"] == 0
    assert exporter.last_export_report["encoding_warnings"] == []

    # Supplementary plane > U+FFFF (e.g. 𠀀) must be AutoCAD-escaped so real AutoCAD 2024 never aborts on import
    ext_path = tmp_path / "ac1021_nonbmp.dxf"
    exporter.export_to_dxf(
        {"01_BOUNDARY": gpd.GeoDataFrame([{"geometry": poly, "name": "镕喆·𠀀"}], crs="EPSG:4326")},
        str(ext_path),
        to_metric=True,
        target_crs="EPSG:32651",
    )
    _, _, _, decoded_ext = read_dxf_with_declared_encoding(ext_path)
    assert r"镕喆·\U+D840\U+DC00" in decoded_ext
    assert exporter.last_export_report["replaced_char_count"] == 1
    assert len(exporter.last_export_report["encoding_warnings"]) == 1

    # Verify 1:1 metric scale (~100m span inside ENTITIES, not VPORT/BLOCKS origin 0.0)
    lines = decoded.splitlines()
    ent_start = lines.index("ENTITIES") + 1
    ent_end = lines.index("ENDSEC", ent_start)
    ent_lines = lines[ent_start:ent_end]
    xs = [float(ent_lines[i + 1]) for i in range(0, len(ent_lines) - 1, 2) if ent_lines[i] == "10"]
    ys = [float(ent_lines[i + 1]) for i in range(0, len(ent_lines) - 1, 2) if ent_lines[i] == "20"]
    assert 90.0 < (max(xs) - min(xs)) < 110.0
    assert 90.0 < (max(ys) - min(ys)) < 110.0

    # Strict readback metadata check
    meta = _dxf_metadata(out_path)
    assert meta["acad_version"] == "AC1021"
    assert meta["codepage"] == "UTF-8"
    assert meta["encoding"] == "utf-8"
    assert meta["entity_counts"]["01_BOUNDARY"] == 2  # 1 LWPOLYLINE + 1 TEXT


def test_dxf_legacy_ac1015_strict_gbk_encoding_warnings_and_gdal_readback(tmp_path):
    poly = Polygon([(125.3300, 43.8900), (125.3310, 43.8900), (125.3310, 43.8910), (125.3300, 43.8910)])
    gbk_ok_label = "长春红旗街历史街区·镕基广场"
    unencodable_label = "生僻测试·𠀀·㎡"
    gdf = gpd.GeoDataFrame(
        [
            {"geometry": poly, "name": gbk_ok_label},
            {"geometry": poly, "name": unencodable_label},
        ],
        crs="EPSG:4326",
    )
    out_path = tmp_path / "legacy_ac1015.dxf"

    exporter = VectorExporter()
    exporter.export_to_dxf(
        {"01_BOUNDARY": gdf}, str(out_path), to_metric=True, target_crs="EPSG:32651", dxf_version="AC1015"
    )

    # Strictly decodable as GBK under declared AC1015 / ANSI_936 (never UTF-8 mismatch!)
    raw = out_path.read_bytes()
    decoded_gbk = raw.decode("gbk", errors="strict")
    assert gbk_ok_label in decoded_gbk
    ver, cp, codec, decoded = read_dxf_with_declared_encoding(out_path)
    assert ver == "AC1015"
    assert cp == "ANSI_936"
    assert codec == "gbk"
    assert exporter.last_export_report["replaced_char_count"] >= 1
    assert len(exporter.last_export_report["encoding_warnings"]) >= 1

    # Independent GDAL/OGR DXF driver readback verifies Chinese label survives without mojibake!
    gdal_gdf = gpd.read_file(str(out_path))
    texts = [str(v) for v in gdal_gdf["Text"].dropna().tolist()] if "Text" in gdal_gdf.columns else []
    assert gbk_ok_label in texts


def test_readback_rejects_mismatched_ac1015_utf8_file(tmp_path):
    """Reproduce the legacy bug (AC1015/ANSI_936 header written as UTF-8) and prove readback rejects it."""
    bad_dxf = tmp_path / "mismatched.dxf"
    lines = [
        "0", "SECTION", "2", "HEADER",
        "9", "$ACADVER", "1", "AC1015",
        "9", "$DWGCODEPAGE", "3", "ANSI_936",
        "0", "ENDSEC",
        "0", "SECTION", "2", "TABLES",
        "0", "TABLE", "2", "LAYER", "5", "2", "100", "AcDbSymbolTable", "70", "5",
        "0", "LAYER", "5", "20", "100", "AcDbSymbolTableRecord", "100", "AcDbLayerTableRecord",
        "2", "01_BOUNDARY", "70", "0", "62", "1", "420", "16711680", "6", "CONTINUOUS",
        "0", "ENDTAB", "0", "ENDSEC",
        "0", "SECTION", "2", "ENTITIES",
        "0", "TEXT", "8", "01_BOUNDARY", "10", "5", "20", "5", "30", "0", "40", "3", "1", "长春红旗街·镕基广场",
        "0", "ENDSEC", "0", "EOF",
    ]
    bad_dxf.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    with pytest.raises((UnicodeDecodeError, ValueError)):
        read_dxf_with_declared_encoding(bad_dxf)
    with pytest.raises((UnicodeDecodeError, ValueError)):
        _dxf_metadata(bad_dxf)


@pytest.mark.parametrize(
    "raw_val,expected",
    [
        # Planning codes (green)
        ("G", "green"),
        ("G1", "green"),
        ("G2", "green"),
        ("G3", "green"),
        ("G11", "green"),
        ("EG", "green"),
        # Explicit Chinese green terms
        ("绿地", "green"),
        ("公园绿地", "green"),
        ("防护绿地", "green"),
        ("广场用地", "green"),
        ("湿地公园", "green"),
        ("口袋公园", "green"),
        # Whole-word English green terms
        ("park", "green"),
        ("green", "green"),
        ("green_space", "green"),
        ("urban park", "green"),
        ("pocket_park", "green"),
        # Formerly misclassified non-green terms (must NOT be green!)
        ("building", "non_green"),
        ("parking", "non_green"),
        ("shopping", "non_green"),
        ("housing", "non_green"),
        ("car_park", "non_green"),
        ("industrial_park", "non_green"),
        ("science_park", "non_green"),
        ("产业园", "non_green"),
        ("工业园", "non_green"),
        ("物流园", "non_green"),
        ("校园", "non_green"),
        ("幼儿园", "non_green"),
        ("停车场", "non_green"),
        ("R2", "non_green"),
        ("B1B2", "non_green"),
        ("C2", "non_green"),
        ("M1", "non_green"),
        ("商住混合", "non_green"),
        # Unknown codes/values tracked explicitly
        ("XYZ_999", "unknown"),
        ("CUSTOM_TBD", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_green_space_classifier_precision(raw_val, expected):
    assert classify_landuse_green_space(raw_val) == expected


def test_formal_dxf_export_over_800_600_400_no_silent_truncation_and_exact_green_space(tmp_path, monkeypatch):
    app, db, _eng = _make_dxf_client(tmp_path, monkeypatch)
    try:
        db.execute(
            "INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (125.30,43.80,125.40,43.90,ST_MakeEnvelope(125.30,43.80,125.40,43.90))"
        )
        # 801 buildings
        b_rows = [
            (
                i + 1, 3, 10.5,
                125.30 + (i % 40) * 0.001,
                43.80 + (i // 40) * 0.001,
                125.30 + (i % 40) * 0.001 + 0.0005,
                43.80 + (i // 40) * 0.001 + 0.0005,
            )
            for i in range(801)
        ]
        db.executemany(
            "INSERT INTO buildings (bldg_id,floor,height_m,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (?,?,?,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
            [(bid, fl, hm, x0, y0, x1, y1, x0, y0, x1, y1) for bid, fl, hm, x0, y0, x1, y1 in b_rows],
        )
        # 601 roads
        r_rows = [
            (i + 1, "secondary", 3, 125.30, 43.80 + i * 0.0001, 125.31, 43.80 + i * 0.0001, f"LINESTRING (125.30 {43.80 + i * 0.0001}, 125.31 {43.80 + i * 0.0001})")
            for i in range(601)
        ]
        db.executemany(
            "INSERT INTO roads (road_id,fclass,level,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (?,?,?,?,?,?,?,ST_GeomFromText(?))",
            r_rows,
        )
        # 401 landuse: first 400 are building/parking/shopping/housing + unknown; #401 is real park
        non_green = ["building", "parking", "shopping", "housing"]
        lu_rows = []
        for i in range(401):
            if i == 399:
                lu_type = "MYSTERY_CODE_77"
            elif i < 400:
                lu_type = non_green[i % 4]
            else:
                lu_type = "park"
            x = 125.30 + (i % 25) * 0.001
            y = 43.85 + (i // 25) * 0.001
            lu_rows.append((i + 1, lu_type, x, y, x + 0.0005, y + 0.0005, x, y, x + 0.0005, y + 0.0005))
        db.executemany(
            "INSERT INTO landuse (lu_id,lu_type,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (?,?,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
            lu_rows,
        )

        with TestClient(app) as client:
            # 1. Default formal export: NO truncation, all 801 buildings, 601 roads, and ONLY the 1 real park!
            resp = client.post(
                "/api/v1/delivery/stage13/export-dxf",
                json={"project_id": "dxf-qa", "target_crs": "EPSG:32651"},
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["acad_version"] == "AC1021"
            assert data["codepage"] == "UTF-8"
            assert data["encoding"] == "utf-8"
            assert data["truncated"] is False

            summary = data["layer_export_summary"]
            assert summary["02_EXISTING_BLDG"] == {
                "total_count": 801, "exported_count": 801, "omitted_count": 0, "omitted_reason": None
            }
            assert summary["04_ROAD_CENTER"] == {
                "total_count": 601, "exported_count": 601, "omitted_count": 0, "omitted_reason": None
            }
            assert summary["05_GREEN_SPACE"] == {
                "total_count": 1, "exported_count": 1, "omitted_count": 0, "omitted_reason": None
            }
            lc = data["landuse_classification"]
            assert lc["total_landuse_count"] == 401
            assert lc["green_matched_count"] == 1
            assert lc["non_green_count"] == 399
            assert lc["unknown_count"] == 1
            assert "MYSTERY_CODE_77" in lc["unknown_values"]

            ver, cp, codec, decoded = read_dxf_with_declared_encoding(data["output_path"])
            assert (ver, cp, codec) == ("AC1021", "UTF-8", "utf-8")
            polys = _count_lwpolylines_by_layer(decoded)
            assert polys["01_BOUNDARY"] == 1
            assert polys["02_EXISTING_BLDG"] == 801
            assert polys["04_ROAD_CENTER"] == 601
            assert polys["05_GREEN_SPACE"] == 1

            # 2. Deterministic ordering: reverse DuckDB row order -> identical DXF content!
            for tbl in ("buildings", "roads", "landuse"):
                db.execute(f"CREATE OR REPLACE TABLE {tbl} AS SELECT * FROM {tbl} ORDER BY rowid DESC")
            resp2 = client.post(
                "/api/v1/delivery/stage13/export-dxf",
                json={"project_id": "dxf-qa", "target_crs": "EPSG:32651"},
            )
            assert resp2.status_code == 200
            assert Path(resp2.json()["output_path"]).read_bytes() == Path(data["output_path"]).read_bytes()

            # 3. Explicit cap: MUST report structured omission metadata (never silent truncation!)
            resp_cap = client.post(
                "/api/v1/delivery/stage13/export-dxf",
                json={
                    "project_id": "dxf-qa",
                    "target_crs": "EPSG:32651",
                    "max_buildings": 200,
                    "max_roads": 100,
                    "max_landuse": 50,
                },
            )
            assert resp_cap.status_code == 200
            cap_data = resp_cap.json()
            assert cap_data["truncated"] is True
            assert cap_data["layer_export_summary"]["02_EXISTING_BLDG"] == {
                "total_count": 801, "exported_count": 200, "omitted_count": 601, "omitted_reason": "explicit_limit"
            }
            assert cap_data["layer_export_summary"]["04_ROAD_CENTER"] == {
                "total_count": 601, "exported_count": 100, "omitted_count": 501, "omitted_reason": "explicit_limit"
            }
            assert cap_data["layer_export_summary"]["05_GREEN_SPACE"]["omitted_count"] == 351
            assert cap_data["layer_export_summary"]["05_GREEN_SPACE"]["omitted_reason"] == "explicit_limit"
            assert len(cap_data["warnings"]) >= 3
    finally:
        db.close()


def test_zero_green_space_never_falls_back_to_arbitrary_first_15_items(tmp_path, monkeypatch):
    app, db, _eng = _make_dxf_client(tmp_path, monkeypatch)
    try:
        db.execute(
            "INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (125.30,43.80,125.32,43.82,ST_MakeEnvelope(125.30,43.80,125.32,43.82))"
        )
        # 25 non-green landuse polygons, ZERO green space
        for i in range(25):
            lu_type = ["building", "parking", "shopping", "housing", "R2", "B1B2", "产业园", "商住混合"][i % 8]
            x = 125.30 + (i % 5) * 0.002
            y = 43.80 + (i // 5) * 0.002
            db.execute(
                "INSERT INTO landuse (lu_id,lu_type,min_lon,min_lat,max_lon,max_lat,geom) "
                "VALUES (?,?,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
                [i + 1, lu_type, x, y, x + 0.001, y + 0.001, x, y, x + 0.001, y + 0.001],
            )
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/delivery/stage13/export-dxf",
                json={"project_id": "dxf-qa", "target_crs": "EPSG:32651"},
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["entity_counts"]["05_GREEN_SPACE"] == 0
            assert data["layer_export_summary"]["05_GREEN_SPACE"]["exported_count"] == 0
            assert data["landuse_classification"]["green_matched_count"] == 0
            assert data["landuse_classification"]["non_green_count"] == 25
    finally:
        db.close()
