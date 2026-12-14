"""Offline white-model source selection, using DuckDB's installed Spatial extension."""
from contextlib import nullcontext

import duckdb
import pytest

from src.core.spatial_engine_v2 import SpatialEngineV2


@pytest.fixture
def workspace(tmp_path):
    with duckdb.connect(":memory:", config={"autoinstall_known_extensions": "false"}) as db:
        db.execute("LOAD spatial")
        eng = SpatialEngineV2.__new__(SpatialEngineV2)
        eng._get_connection = lambda _: db
        eng.ensure_project_initialized = lambda _: None
        eng._get_project_lock = lambda _: nullcontext()
        eng._ensure_empty_schema(db, tmp_path)
        db.execute("""
            INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (0,0,1,1,ST_MakeEnvelope(0,0,1,1)), (2,2,3,3,ST_MakeEnvelope(2,2,3,3));
            INSERT INTO plots (plot_id,name,min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (1,'P',0,0,1,1,ST_MakeEnvelope(0,0,1,1));
            INSERT INTO buildings (bldg_id,min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (1,.2,.2,.3,.3,ST_MakeEnvelope(.2,.2,.3,.3));
            INSERT INTO roads (road_id,fclass,min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (1,'main',0,0,1,1,ST_GeomFromText('LINESTRING (0 0,1 1)'));
            INSERT INTO water (water_id,fclass,min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (1,'lake',.4,.4,.6,.6,ST_MakeEnvelope(.4,.4,.6,.6));
            CREATE TABLE fused_mvt_buildings AS SELECT * FROM buildings;
            INSERT INTO fused_mvt_buildings (bldg_id,min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (2,.6,.7,.7,.8,ST_MakeEnvelope(.6,.7,.7,.8));
            CREATE TABLE fused_mvt_roads AS SELECT * FROM roads;
            INSERT INTO fused_mvt_roads (road_id,fclass,min_lon,min_lat,max_lon,max_lat,geom)
              VALUES (2,'local',0,0,1,1,ST_GeomFromText('LINESTRING (0 1,1 0)'));
            CREATE TABLE fused_mvt_water AS SELECT * FROM water WHERE FALSE;
        """)
        yield db, lambda **kw: eng.get_white_model_scene(project_id="test", context_pad_ratio=0, **kw)


def test_primary_only_and_legacy_default(workspace):
    db, read = workspace
    original = read(include_osm_context=False)
    assert original["include_osm_context"] is False
    assert original["source"] == {k: k for k in ("buildings", "roads", "water", "boundary")}
    assert original["plots"][0]["bldg_count"] == len(original["buildings"]) == 1
    assert len(original["roads"]) == 1
    mixed = read()
    assert mixed == read(include_osm_context=True)
    assert mixed["source"] == dict(original["source"], buildings="fused_mvt_buildings", roads="fused_mvt_roads")
    assert mixed["plots"][0]["bldg_count"] == len(mixed["buildings"]) == 2
    assert len(mixed["roads"]) == 2
    for key in ("query_bbox", "focus_bbox", "boundary_rings", "water"):
        assert mixed[key] == original[key]
    assert read(include_osm_context=False) == original
    assert db.execute("SELECT count(*) FROM buildings").fetchone() == (1,)


def test_no_hidden_context_or_false_provenance(workspace):
    db, read = workspace
    db.execute("INSERT INTO fused_mvt_water (geom) VALUES (NULL)")
    assert read()["source"]["water"] == "water"
    db.execute("DELETE FROM buildings; DELETE FROM boundary; DELETE FROM water;")
    base = read(include_osm_context=False)
    assert not base["buildings"] and base["plots"][0]["bldg_count"] == 0
    assert base["source"] == {"buildings": None, "roads": "roads", "water": None, "boundary": None}
    cut = read(scope="bbox", bbox=[.01,.01,.1,.1])
    assert not cut["buildings"] and cut["source"]["buildings"] is None
    assert cut["query_bbox"] == [.01,.01,.1,.1]


def test_same_geometry_same_order_even_after_rescan(workspace):
    db, read = workspace
    db.execute("""
        INSERT INTO fused_mvt_water (fclass,min_lon,min_lat,max_lon,max_lat,geom)
          VALUES ('canal',.4,.7,.6,.9,ST_MakeEnvelope(.4,.7,.6,.9)),
                 ('lake',.4,.4,.6,.6,ST_MakeEnvelope(.4,.4,.6,.6));
        UPDATE fused_mvt_buildings SET bldg_id=1;
    """)
    expected = read(max_buildings=1)
    assert expected["source"]["water"] == "fused_mvt_water"
    for tbl in ("boundary", "fused_mvt_buildings", "fused_mvt_roads", "fused_mvt_water"):
        db.execute(f"CREATE OR REPLACE TABLE {tbl} AS SELECT * FROM {tbl} ORDER BY rowid DESC")
    assert read(max_buildings=1) == expected
