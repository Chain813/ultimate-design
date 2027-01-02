"""End-to-end tests for Track 4 Planner-Native Zero-JSON Data Strategy.

Covers:
1. CGCS2000 (EPSG:4490, EPSG:4526 3-degree zone) and Xi'an 80 (EPSG:4610) shapefile reprojection in overlay_shapefile.
2. Excel (.xlsx) POI ingestion with Chinese headers + GCJ-02/BD-09 coord transform in SpatialEngineV2.
3. KML / KMZ Placemark ingestion and DXF direct boundary ingestion in SpatialEngineV2.
4. Preset bbox workspace boundary provenance stamping (origin="preset_seed").
5. GET /api/v1/assets/catalog returning planner-friendly tutorial & sample_columns.
6. GET /api/v1/assets/templates/{kind}.xlsx downloadable Chinese-header Excel templates.
7. POST /api/v1/assets/smart-analyze for Excel, KML, DXF, and binary DWG guidance.
8. POST /api/v1/assets/convert-geometry for CGCS2000 SHP.zip, KML, and DXF.
"""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import ezdxf
from fastapi import FastAPI
from fastapi.testclient import TestClient
import geopandas as gpd
import openpyxl
import pyogrio
import pytest
from shapely.geometry import Point, Polygon, box, shape

from desktop.backend import overlay_shapefile
from desktop.backend.routers import site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project


PID = "planner_ingest_qa"
TOKEN = "qa-tok"


def _make_shapefile_zip(tmp_path: Path, geom, epsg: int, stem: str = "site", title: str = "测试地块") -> bytes:
    shp_dir = tmp_path / f"shp_{stem}_{epsg}"
    shp_dir.mkdir(parents=True, exist_ok=True)
    shp_path = shp_dir / f"{stem}.shp"
    gdf = gpd.GeoDataFrame({"name": [title]}, geometry=[geom], crs="EPSG:4326").to_crs(epsg)
    pyogrio.write_dataframe(gdf, shp_path, driver="ESRI Shapefile", encoding="UTF-8")
    buf = BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as zf:
        for part in sorted(shp_dir.glob(f"{stem}.*")):
            zf.write(part, arcname=part.name)
    return buf.getvalue()


def _make_poi_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["名称", "类别", "经度", "纬度", "地址"])
    ws.append(["伪满皇宫博物院", "文化旅游", 125.3418, 43.9001, "光复北路5号"])
    ws.append(["第一实验幼儿园", "教育设施", 125.3385, 43.8974, "陕西路18号"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_kml_bytes() -> bytes:
    kml = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <Placemark>
      <name>奥维导出红线</name>
      <Polygon>
        <outerBoundaryIs>
          <LinearRing>
            <coordinates>
              125.335,43.895,0 125.345,43.895,0 125.345,43.902,0 125.335,43.902,0 125.335,43.895,0
            </coordinates>
          </LinearRing>
        </outerBoundaryIs>
      </Polygon>
    </Placemark>
  </Document>
</kml>"""
    return kml.encode("utf-8")


def _make_wgs84_dxf_bytes() -> bytes:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(125.336, 43.896), (125.344, 43.896), (125.344, 43.901), (125.336, 43.901)],
        close=True,
        dxfattribs={"layer": "01_BOUNDARY"},
    )
    from io import StringIO

    sio = StringIO()
    doc.write(sio)
    return sio.getvalue().encode("utf-8")


@pytest.fixture
def qa_env(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(site_assets, "DATA_FILES", {"rag": tmp_path / "unused"})

    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    engine.create_project(PID, "规划师零JSON测试", city="长春市")
    reg = engine._ensure_registry()
    reg["active_project_id"] = PID
    engine._write_registry(reg)

    app = FastAPI()
    app.include_router(site_assets.router)

    @app.middleware("http")
    async def bind_active(request, call_next):
        with bind_project(PID):
            return await call_next(request)

    try:
        with TestClient(app, headers={"X-UD-Token": TOKEN}) as client:
            yield engine, client, tmp_path
    finally:
        for conn in engine._connections.values():
            conn.close()


@pytest.mark.parametrize("epsg", [4490, 4526, 4610])
def test_overlay_shapefile_supports_cgcs2000_and_xian80(tmp_path, epsg):
    geom = box(114.04, 22.53, 114.06, 22.55)
    raw_zip = _make_shapefile_zip(tmp_path, geom, epsg=epsg, stem=f"zone_{epsg}", title="深圳规划红线")
    fc = overlay_shapefile.decode(raw_zip)
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) == 1
    restored = shape(fc["features"][0]["geometry"])
    assert restored.geom_type == "Polygon"
    assert restored.hausdorff_distance(geom) < 1e-4
    assert fc["features"][0]["properties"]["name"] == "深圳规划红线"


def test_xlsx_poi_ingestion_chinese_headers_and_gcj02_transform(qa_env):
    engine, client, tmp_path = qa_env
    xlsx_path = tmp_path / "调研POI.xlsx"
    xlsx_path.write_bytes(_make_poi_xlsx_bytes())

    res = engine.ingest_local_file("poi", xlsx_path, project_id=PID, coord_system="gcj02")
    assert res["status"] == "ok"
    assert res["feature_count"] == 2

    conn = engine._get_connection(PID)
    rows = conn.execute("SELECT name, category, lon, lat FROM poi ORDER BY poi_id").fetchall()
    assert len(rows) == 2
    assert rows[0][0] == "伪满皇宫博物院"
    assert rows[0][1] == "文化旅游"
    # GCJ-02 -> WGS-84 shifts coordinates by a small observable offset (~0.001-0.01 deg)
    assert abs(rows[0][2] - 125.3418) > 1e-4
    assert abs(rows[0][3] - 43.9001) > 1e-4

    # Also verify HTTP upload route accepts .xlsx + coord_system
    resp = client.post(
        "/api/v1/assets/ingest/upload",
        data={"project_id": PID, "layer_type": "poi", "coord_system": "wgs84"},
        files={"file": ("poi_cn.xlsx", _make_poi_xlsx_bytes())},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["feature_count"] == 2


def test_kml_kmz_and_dxf_boundary_ingestion(qa_env):
    engine, _, tmp_path = qa_env

    # KML Placemark ingestion
    kml_path = tmp_path / "redline.kml"
    kml_path.write_bytes(_make_kml_bytes())
    res_kml = engine.ingest_local_file("boundary", kml_path, project_id=PID)
    assert res_kml["status"] == "ok"
    assert res_kml["feature_count"] == 1

    # KMZ ingestion
    kmz_path = tmp_path / "redline.kmz"
    with ZipFile(kmz_path, "w", ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", _make_kml_bytes())
    res_kmz = engine.ingest_local_file("boundary", kmz_path, project_id=PID)
    assert res_kmz["status"] == "ok"
    assert res_kmz["feature_count"] == 1

    # Direct DXF ingestion
    dxf_path = tmp_path / "cad_redline.dxf"
    dxf_path.write_bytes(_make_wgs84_dxf_bytes())
    res_dxf = engine.ingest_local_file("boundary", dxf_path, project_id=PID)
    assert res_dxf["status"] == "ok"
    assert res_dxf["feature_count"] == 1


def test_preset_bbox_stamps_preset_seed_provenance(qa_env):
    engine, _, _ = qa_env
    preset_pid = "preset_provenance_test"
    engine.create_project(
        preset_pid,
        "杭州示范基地",
        city="杭州市",
        bbox=[120.14, 30.25, 120.16, 30.27],
    )
    conn = engine._get_connection(preset_pid)
    row = conn.execute(
        "SELECT payload_json FROM stage_bus WHERE stage_code='00' AND key='layer_source_boundary'"
    ).fetchone()
    assert row is not None
    meta = json.loads(row[0])
    assert meta["origin"] == "preset_seed"
    assert meta["count"] == 1
    assert meta.get("revision")


def test_catalog_includes_tutorial_and_sample_columns(qa_env):
    _, client, _ = qa_env
    resp = client.get("/api/v1/assets/catalog")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    cats = {c["id"]: c for c in payload["categories"]}
    assert "boundary" in cats
    assert "poi" in cats
    assert isinstance(cats["boundary"].get("tutorial"), dict)
    assert cats["boundary"]["tutorial"].get("summary")
    assert isinstance(cats["poi"].get("sample_columns"), list)
    assert len(cats["poi"]["sample_columns"]) >= 3
    assert ".xlsx" in cats["poi"]["accept"]
    assert ".kml" in cats["boundary"]["accept"]
    assert ".dxf" in cats["boundary"]["accept"]


@pytest.mark.parametrize("kind", ["poi", "population_facilities", "vitality", "ownership"])
def test_excel_template_downloads(qa_env, kind):
    _, client, _ = qa_env
    resp = client.get(f"/api/v1/assets/templates/{kind}.xlsx")
    assert resp.status_code == 200, resp.text
    assert "spreadsheetml" in resp.headers.get("content-type", "")
    wb = openpyxl.load_workbook(BytesIO(resp.content))
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    assert len(headers) >= 5
    assert all(isinstance(h, str) and h.strip() for h in headers)
    assert ws.max_row >= 3
    assert "填报说明" in wb.sheetnames


def test_smart_analyze_excel_kml_dxf_and_binary_dwg(qa_env):
    _, client, _ = qa_env

    # 1. Excel POI
    r_xlsx = client.post(
        "/api/v1/assets/smart-analyze",
        files={"file": ("调研POI表.xlsx", _make_poi_xlsx_bytes())},
    )
    assert r_xlsx.status_code == 200, r_xlsx.text
    d_xlsx = r_xlsx.json()
    assert d_xlsx["file_family"] == "tabular_excel"
    assert d_xlsx["suggested_layer"] == "poi"
    assert "经度" in d_xlsx["columns"] and "纬度" in d_xlsx["columns"]
    assert len(d_xlsx["sample_rows"]) == 2
    assert "POI" in d_xlsx["summary"]

    # 2. KML redline
    r_kml = client.post(
        "/api/v1/assets/smart-analyze",
        files={"file": ("红线范围.kml", _make_kml_bytes())},
    )
    assert r_kml.status_code == 200, r_kml.text
    d_kml = r_kml.json()
    assert d_kml["file_family"] == "gis_kml"
    assert d_kml["suggested_layer"] == "boundary"
    assert d_kml["feature_count"] == 1

    # 3. DXF CAD
    r_dxf = client.post(
        "/api/v1/assets/smart-analyze",
        files={"file": ("总图红线.dxf", _make_wgs84_dxf_bytes())},
    )
    assert r_dxf.status_code == 200, r_dxf.text
    d_dxf = r_dxf.json()
    assert d_dxf["file_family"] == "cad_dxf"
    assert d_dxf["feature_count"] == 1

    # 4. Binary DWG returns friendly Chinese blocked guidance
    r_dwg = client.post(
        "/api/v1/assets/smart-analyze",
        files={"file": ("legacy.dwg", b"AC1027\x00\x00\x01\x02binarydwg")},
    )
    assert r_dwg.status_code == 200, r_dwg.text
    d_dwg = r_dwg.json()
    assert d_dwg["status"] == "blocked"
    assert "2010 DXF" in d_dwg["summary"]


def test_convert_geometry_endpoint_for_picker(qa_env, tmp_path):
    _, client, _ = qa_env

    # CGCS2000 SHP.zip -> WGS84 GeoJSON
    raw_zip = _make_shapefile_zip(tmp_path, box(114.04, 22.53, 114.06, 22.55), epsg=4526, stem="cgcs")
    r_shp = client.post(
        "/api/v1/assets/convert-geometry",
        data={"geometry_hint": "polygon"},
        files={"file": ("cgcs2000_redline.zip", raw_zip)},
    )
    assert r_shp.status_code == 200, r_shp.text
    p_shp = r_shp.json()
    assert p_shp["feature_count"] == 1
    assert p_shp["geojson"]["type"] == "FeatureCollection"
    assert "已载入 1 个" in p_shp["summary"]

    # KML -> GeoJSON
    r_kml = client.post(
        "/api/v1/assets/convert-geometry",
        data={"geometry_hint": "polygon"},
        files={"file": ("ovital.kml", _make_kml_bytes())},
    )
    assert r_kml.status_code == 200, r_kml.text
    assert r_kml.json()["feature_count"] == 1

    # DXF -> GeoJSON
    r_dxf = client.post(
        "/api/v1/assets/convert-geometry",
        data={"geometry_hint": "polygon"},
        files={"file": ("site.dxf", _make_wgs84_dxf_bytes())},
    )
    assert r_dxf.status_code == 200, r_dxf.text
    assert r_dxf.json()["feature_count"] == 1
