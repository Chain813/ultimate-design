"""Synthetic standalone workspaces only. No downloads from a network or writes to actual user data."""
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import geopandas as gpd
import pyogrio
import pytest
import shapely
from pyproj import CRS

from desktop.backend import boundary_export as export
from desktop.backend.routers import site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

URL = "/api/v1/assets/boundary/export"
AUTH = {"X-UD-Token": "fixture"}
SHAPES = [
    "POLYGON ((104.123456789123 30, 106 30, 106 33, 105 32, 104 33, 104.123456789123 30),"
    "(104.6 30.2, 104.6 31, 105.2 31, 105.2 30.2, 104.6 30.2))",
    "MULTIPOLYGON (((110 31, 111 31, 111 32, 110 31)),((113 31, 114 31, 114 32, 113 31)))",
]


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    engine.create_project("alpha", "甲")
    reg = engine._ensure_registry()
    reg["projects"]["other"] = {"project_id": "other"}
    reg["active_project_id"] = "alpha"
    engine._write_registry(reg)
    db = engine._get_connection("alpha")
    db.executemany("INSERT INTO boundary(id,name,geom) VALUES (?, ?, ST_GeomFromText(?))",
                   [(1, "范围一", SHAPES[0]), (2, "群岛", SHAPES[1])])
    engine._normalize_geom_crs(db, "boundary")
    rev = engine.get_project_viewport("alpha")["fit_revision"]
    db.execute("INSERT INTO plots(plot_id,geom) VALUES (7,ST_MakeEnvelope(0,0,1,1))")
    db.execute("INSERT INTO stage_bus VALUES ('00','draft','{}',0)")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)

    def forbidden(*args, **kwargs):
        pytest.fail("Do not initialize, analyze or export a limited map preview")

    for name in ("ensure_project_initialized", "_get_connection", "get_layer_geojson", "get_fused_plots_geojson"):
        monkeypatch.setattr(engine, name, forbidden)
    app = FastAPI()

    @app.middleware("http")
    async def active(request, call_next):
        with bind_project("alpha"):
            return await call_next(request)

    app.include_router(site_assets.router)
    try:
        with TestClient(app) as client:
            def get(fmt="geojson", pid="alpha", revision=rev, headers=AUTH):
                return client.get(URL, params={"project_id": pid, "revision": revision, "format": fmt}, headers=headers)
            yield SimpleNamespace(get=get, db=db, engine=engine, reg=reg, rev=rev, client=client)
    finally:
        db.close()


def test_downloads_round_trip_current_table_without_mutating(qa, tmp_path):
    def before():
        return (qa.db.execute("SELECT id,name,ST_AsWKB(geom) FROM boundary ORDER BY id").fetchall(),
                qa.db.execute("SELECT * FROM stage_bus").fetchall(), qa.engine.registry_path.read_bytes(),
                qa.engine.get_project_version("alpha"))
    original = before()
    for fmt, ext, media in [("geojson", "geojson", "application/geo+json"), ("shp", "zip", "application/zip")]:
        resp = qa.get(fmt)
        assert resp.status_code == 200, resp.text[:200]
        assert resp.headers["content-type"] == media and resp.headers["cache-control"] == "no-store"
        assert resp.headers["content-disposition"] == f'attachment; filename="study_boundary_alpha_{qa.rev}.{ext}"'
        if fmt == "shp":
            with ZipFile(BytesIO(resp.content)) as archive:
                assert set(archive.namelist()) == {"study_boundary."+s for s in ("shp", "shx", "dbf", "prj", "cpg")}
                assert archive.read("study_boundary.cpg").strip().upper().replace(b"-", b"") == b"UTF8"
                assert CRS.from_wkt(archive.read("study_boundary.prj").decode()).to_epsg() == 4326
                for name in archive.namelist():
                    (tmp_path / name).write_bytes(archive.read(name))
        else:
            assert resp.json()["type"] == "FeatureCollection"
            assert len(resp.json()["features"][0]["geometry"]["coordinates"]) == 2
            (tmp_path / "study_boundary.geojson").write_bytes(resp.content)
        frame = gpd.read_file(tmp_path / ("study_boundary.shp" if fmt=="shp" else "study_boundary.geojson"),
                              engine="pyogrio")
        assert frame.crs.to_epsg() == 4326
        assert frame["name"].tolist() == ["范围一", "群岛"]
        assert frame["id"].tolist() == [1, 2]
        for shape, (_, _, wkb) in zip(frame.geometry, original[0], strict=True):
            source = shapely.from_wkb(wkb)
            assert shape.equals(source) and shape.normalize().wkb == source.normalize().wkb
        assert before() == original


def test_auth_project_source_and_revisions(qa):
    assert qa.get(headers={}).status_code == 401
    assert qa.get(pid="../alpha").status_code == qa.get("csv").status_code == 422
    assert qa.get(pid="other").status_code == qa.get(revision="f"*32).status_code == 409
    assert qa.client.get(URL, headers=AUTH).status_code == 422
    qa.db.execute("DELETE FROM boundary")
    assert qa.get().status_code == 404  # plots and draft data still exist
    qa.db.execute("DROP TABLE boundary")
    qa.db.execute("CREATE VIEW boundary AS SELECT plot_id AS id,name,geom FROM plots")
    assert qa.get("shp").status_code == 404


def test_queued_export_discards_stale_binding(qa, monkeypatch):
    encode = export._geojson

    def switch(*args):
        qa.reg["active_project_id"] = "other"
        qa.engine._write_registry(qa.reg)
        return encode(*args)

    monkeypatch.setattr(export, "_geojson", switch)
    assert qa.get().status_code == 409  # request remains bound to alpha


def test_bad_rows_are_never_silently_omitted(qa):
    qa.db.execute("INSERT INTO boundary(id,name,geom) VALUES (3,'不可省略',NULL)")
    assert qa.get().status_code == 422
    for wkt in ("POINT (1 1)", "POLYGON ((0 0, 1 1, 1 0, 0 1, 0 0))", "POLYGON ((181 0,182 0,182 1,181 0))"):
        qa.db.execute("UPDATE boundary SET geom=ST_GeomFromText(?) WHERE id=3", [wkt])
        rev = qa.db.execute("SELECT md5(string_agg(sig,'' ORDER BY sig)) FROM "
                            "(SELECT md5(ST_AsWKB(geom)) sig FROM boundary)").fetchone()[0]
        assert qa.get(revision=rev).status_code == 422


def test_no_silent_dbf_truncation_or_fake_zip(qa, monkeypatch):
    qa.db.execute("UPDATE boundary SET name=repeat('红',100)")
    assert qa.get("shp").status_code == 422
    assert qa.get().json()["features"][0]["properties"]["name"] == "红"*100
    monkeypatch.setattr(pyogrio, "list_drivers", lambda: {})
    assert qa.get("shp").status_code == 503
    assert qa.get().status_code == 200


def test_no_map_preview_row_limit(qa):
    qa.db.execute("INSERT INTO boundary(id,geom) SELECT i+3,ST_MakeEnvelope(0,0,1,1) FROM range(49999) t(i)")
    revision = qa.db.execute("SELECT md5(string_agg(s,'' ORDER BY s)) FROM "
                             "(SELECT md5(ST_AsWKB(geom)) s FROM boundary)").fetchone()[0]
    with bind_project("alpha"):
        assert len(export._snapshot(qa.engine, "alpha", revision)) == 50001
