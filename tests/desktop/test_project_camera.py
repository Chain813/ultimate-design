"""Desktop focus uses only this project's real spatial inputs."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop.backend.routers import diagnosis, site_assets, system
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import get_active_project_id, set_active_project_id


def test_layer_union_and_exact_boundary_revision(tmp_path):
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    key = "map_a"
    engine.create_project(key, "A")
    db = engine._get_connection(key)
    try:
        def view():
            return engine.get_project_viewport(key)

        db.execute("CREATE TABLE osm_context_roads AS SELECT ST_Point(5,5) geom")
        db.execute("INSERT INTO poi(geom) VALUES (ST_Point(190,0)), (NULL)")
        assert view()["center"] is None
        db.execute("INSERT INTO roads(geom) VALUES (ST_GeomFromText('LINESTRING(0 0, 1 0)'))")
        assert view()["center"] == [0.5, 0] and view()["bbox"] is None
        db.execute("INSERT INTO poi(geom) VALUES (ST_Point(0.5, 3))")
        db.execute("INSERT INTO landuse(geom) VALUES (ST_MakeEnvelope(-1,-1,2,2))")
        db.execute("INSERT INTO buildings(geom) VALUES (ST_MakeEnvelope(1,1,4,2))")
        assert view()["bbox"] == [-1,-1,4,3]
        # Concave polygon with hole, separate island and an invalid polygon.
        db.execute("""INSERT INTO boundary(geom) VALUES
          (ST_GeomFromText('POLYGON((0 0,2 0,2 2,1 1.5,0 2,0 0),(.2 .2,.2 .4,.4 .4,.4 .2,.2 .2))')),
          (ST_MakeEnvelope(3,2,4,4)),(ST_GeomFromText('POLYGON((9 9,10 10,9 10,10 9,9 9))'))""")
        a = view()
        assert a["bbox"] == [0,0,4,4] and a["fit_source"] == "boundary"
        db.execute("INSERT INTO poi(geom) VALUES (ST_Point(24, 30))")
        assert view()["fit_revision"] == a["fit_revision"]
        db.execute("UPDATE boundary SET geom=ST_MakeEnvelope(0,0,2,2) WHERE ST_XMin(geom)=0")
        assert view()["bbox"] == a["bbox"] and view()["fit_revision"] != a["fit_revision"]
    finally:
        db.close()


def test_blank_and_drawn_boundary_roundtrip(monkeypatch, tmp_path):
    previous = get_active_project_id()
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    app = FastAPI()
    for r in (system, diagnosis, site_assets):
        app.include_router(r.router)
    try:
        with TestClient(app) as c:
            project = c.post("/api/v1/system/projects", json={"project_id":"plain","name":"成都","city":"成都"})
            assert project.json()["viewport"]["fit_source"] == "empty"

            def upload(ring):
                blob = '{"type":"Polygon","coordinates":[' + ring + ']}'
                return c.post("/api/v1/assets/ingest/upload", files={"file": ("site.geojson", blob)},
                              data={"project_id":"plain","layer_type":"boundary"})

            assert upload("[[104,30],[104,31],[105,31],[104,30]]").status_code == 200
            assert upload("[[0,0],[1,1],[0,1],[1,0],[0,0]]").status_code == 422
            p = c.get("/api/v1/diagnosis/fused-plots").json()
            assert p["viewport"]["bbox"] == [104,30,105,31]
            assert p["plots"] == [] and not p["target_plot"]
    finally:
        set_active_project_id(previous)
        for conn in engine._connections.values():
            conn.close()
