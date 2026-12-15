"""Single-use CRS hints: actual FastAPI imports and GDAL readback in synthetic workspaces."""
from io import BytesIO
import json
from shutil import copyfile
from types import SimpleNamespace

import geopandas as gpd
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pyogrio
import pytest
from shapely.geometry import box, mapping, shape

from desktop.backend.routers import site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project


PID = "crs_fixture"
URL = "/api/v1/assets"
REGION = box(104.06, 30.66, 104.068, 30.665)


@pytest.fixture
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "synthetic")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(site_assets, "DATA_FILES", {"rag": tmp_path / "unused"})
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    engine.create_project(PID, "测试")
    reg = engine._ensure_registry()
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    db = engine._get_connection(PID)
    db.execute("INSERT INTO plots(plot_id, geom) VALUES (9,ST_MakeEnvelope(104,30,105,31))")
    app = FastAPI()
    app.include_router(site_assets.router)

    @app.middleware("http")
    async def select_fixture(request, call_next):
        with bind_project(PID):
            return await call_next(request)

    frame = gpd.GeoDataFrame({"name": ["红线"]}, geometry=[REGION], crs=4326)
    tagged = tmp_path / "degrees.shp"
    projected = tmp_path / "meters.shp"
    plain = tmp_path / "unknown.shp"
    for path, crs in ((tagged, 4326), (projected, 3857)):
        pyogrio.write_dataframe(frame.to_crs(crs), path, driver="ESRI Shapefile", encoding="UTF-8")
    for ext in (".shp", ".shx", ".dbf", ".cpg"):
        copyfile(projected.with_suffix(ext), plain.with_suffix(ext))

    def snapshot():
        return (
            engine.get_project_version(PID), engine.get_project_viewport(PID),
            db.execute("SELECT id, name, ST_AsWKB(geom) FROM boundary ORDER BY id").fetchall(),
            db.execute("SELECT plot_id, ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall(),
            db.execute("SELECT * FROM stage_bus ORDER BY stage_code, key").fetchall(),
        )

    try:
        with TestClient(app, headers={"X-UD-Token": "synthetic"}) as client:
            def upload(geom, crs=None, filename="area.geojson"):
                fields = {"project_id": PID, "layer_type": "boundary"}
                if crs:
                    fields["source_crs"] = crs
                return client.post(URL + "/ingest/upload", data=fields,
                                   files={"file": (filename, json.dumps(mapping(geom)))})

            def local(path, crs=None):
                return client.post(URL + "/ingest/local", json={
                    "project_id": PID, "file_path": str(path), "layer_type": "boundary", "source_crs": crs,
                })

            def readback():
                params = {"project_id": PID, "revision": snapshot()[1]["fit_revision"]}
                geo = client.get(URL + "/boundary/export", params={**params, "format": "geojson"})
                shp = client.get(URL + "/boundary/export", params={**params, "format": "shp"})
                assert geo.status_code == shp.status_code == 200
                restored = pyogrio.read_dataframe(BytesIO(shp.content))
                assert restored.crs.to_epsg() == 4326
                assert restored.geometry[0].hausdorff_distance(REGION) < 1e-9
                assert shape(geo.json()["features"][0]["geometry"]).hausdorff_distance(REGION) < 1e-9

            def preflight():
                return client.post(URL + "/osm/preflight", json={
                    "project_id": PID, "revision": snapshot()[1]["fit_revision"], "layers": ["buildings"],
                })

            yield SimpleNamespace(engine=engine, tagged=tagged, projected=projected, plain=plain,
                                  upload=upload, local=local, snapshot=snapshot, readback=readback, preflight=preflight)
    finally:
        for connection in engine._connections.values():
            connection.close()


def test_conflict_rejected_before_replacing_any_business_data(qa):
    assert qa.upload(box(104.01, 30.61, 104.02, 30.62)).status_code == 200
    before = qa.snapshot()
    for attempt in (
        lambda: qa.local(qa.tagged, "EPSG:3857"),
        lambda: qa.upload(REGION, "EPSG:3857"),
        lambda: qa.local(qa.projected, "EPSG:4326"),
        lambda: qa.local(qa.tagged, "EPSG:4490"),
    ):
        result = attempt()
        assert result.status_code == 422 and "冲突" in result.json()["detail"]
        assert qa.snapshot() == before


def test_missing_crs_needs_one_specific_hint(qa):
    before = qa.snapshot()
    assert qa.local(qa.plain).status_code == 422
    assert qa.snapshot() == before
    assert qa.local(qa.plain, " EPSG:3857 ").status_code == 200
    qa.readback()
    before = qa.snapshot()
    assert qa.local(qa.plain).status_code == 422
    with pytest.raises(ValueError, match="单个未标注文件"):
        qa.engine.ingest_local_layers({"boundary": qa.plain, "plots": qa.plain}, PID, "EPSG:3857")
    assert qa.snapshot() == before


def test_tagged_degrees_and_meters_allow_equivalent_definitions(qa):
    for path, hint in ((qa.tagged, None), (qa.tagged, "OGC:CRS84"), (qa.projected, None),
                       (qa.projected, "ESRI:102100"), (qa.projected, "EPSG:900913")):
        assert qa.local(path, hint).status_code == 200
        qa.readback()
    assert qa.upload(REGION, "4326").status_code == 200
    qa.readback()


def test_osm_accepts_user_boundary_independently_of_its_filename(qa):
    for name in ("Boundary_Scope.geojson", "boundary_scope.geojson", "study-area.geojson"):
        assert qa.upload(REGION, filename=name).status_code == 200
        qa.readback()
        assert qa.preflight().status_code == 200
    before = qa.snapshot()
    assert qa.local(qa.tagged, "EPSG:3857").status_code == 422
    assert qa.snapshot() == before
    assert qa.preflight().status_code == 200


def test_osm_declines_actual_demo_even_after_rename_and_reorientation(qa):
    sample = spatial.GIS_DIR / "Boundary_Scope.geojson"
    demo = pyogrio.read_dataframe(sample).geometry.iloc[0]
    assert qa.local(sample).status_code == 200
    assert qa.preflight().status_code == 409
    for geometry in (demo, demo.reverse()):
        assert qa.upload(geometry, filename="user-study.geojson").status_code == 200
        assert qa.preflight().status_code == 409
