"""Import is atomic; synthetic projected coordinates must not contaminate a live site."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyproj import Geod
import pytest
from shapely import from_wkb
from shapely.geometry import LineString, MultiLineString, box, mapping

from desktop.backend.routers import diagnosis, site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project


PID = "qa_ingest"
INGEST = "/api/v1/assets/ingest/upload"
SCOPE = [118.77, 32.05, 118.7705, 32.0505]


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    engine.create_project(PID, "QA", bbox=SCOPE)
    db = engine._get_connection(PID)
    app = FastAPI()
    app.include_router(site_assets.router)
    app.include_router(diagnosis.router)
    reg = engine._ensure_registry()
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    try:
        with bind_project(PID), TestClient(app, headers={"X-UD-Token": "fixture"}) as client:
            yield client, engine, db
    finally:
        for conn in engine._connections.values():
            conn.close()


def upload(client, layer, content, suffix="csv"):
    return client.post(INGEST, data={"layer_type": layer, "project_id": PID},
                       files={"file": (f"site.{suffix}", content)})


def features(*rows):
    return json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": mapping(g), "properties": props} for g, props in rows],
    })


@pytest.mark.parametrize("layer", ["poi", "traffic", "gvi", "nlp"])
def test_reject_partial_bad_csv_before_replacement(project, layer):
    client, engine, db = project
    header = "longitude,latitude,text,GVI\n"
    # Outside the study area but still valid WGS84.
    good = "-122.677,45.519,ok,0\n"
    assert upload(client, layer, header + good).status_code == 200
    before = engine.get_project_version(PID)
    for broken in ["222,30", "13,-95", "NaN,12", "inf,33", "x,36", ",0"]:
        r = upload(client, layer, header + good + broken + ",invalid,0\n")
        assert r.status_code == 422 and "WGS84" in r.json()["detail"]
        assert engine.get_project_version(PID) == before
        assert db.execute(f"SELECT lon,lat FROM {layer}").fetchall() == [(-122.677, 45.519)]
    assert upload(client, layer, header + "0,0,prime,0\n").status_code == 200
    assert db.execute(f"SELECT lon,lat FROM {layer}").fetchall() == [(0., 0.)]


def test_text_without_location_has_no_point(project):
    client, _, db = project
    for doc in ("text,score\nhello,0.5\n", "lon,lat,text\n,,hello\n"):
        assert upload(client, "nlp", doc).status_code == 200
        assert db.execute("SELECT geom FROM nlp").fetchall() == [(None,)]


def test_duplicate_plot_ids_not_saved_or_exposed_as_server_error(project):
    client, engine, db = project
    before = engine.get_project_version(PID)
    data = features((box(104, 30, 104.01, 30.01), {"OBJECTID": 3}),
                    (box(104.1, 30, 104.11, 30.01), {"OBJECTID": 3}))
    res = upload(client, "plots", data, "geojson")
    assert res.status_code == 422 and "OBJECTID" in res.json()["detail"]
    assert engine.get_project_version(PID) == before
    assert db.execute("SELECT COUNT(*) FROM plot_massing_schemes").fetchone() == (4,)
    assert db.execute("SELECT COUNT(DISTINCT plot_id) FROM plots").fetchone() == (4,)
    db.execute("UPDATE plots SET plot_id = 1 WHERE plot_id=2")  # emulate an old saved database
    res = client.post("/api/v1/diagnosis/target-plot", json={"project_id": PID, "plot_id": 1})
    assert res.status_code == 422 and "OBJECTID" in res.json()["detail"]


def test_schemes_require_same_id_and_geometry_and_cancel_restores_all(project, tmp_path):
    client, engine, db = project
    old = db.execute("SELECT plot_id, ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall()
    points = {pid: from_wkb(blob) for pid, blob in old}
    original = db.execute("SELECT * FROM plot_massing_schemes ORDER BY plot_id").fetchall()
    data = features((points[1].reverse(), {"OBJECTID": 1}), (box(104, 30, 104.01, 30.01), {"OBJECTID": 2}))
    f = tmp_path / "replacement.geojson"
    f.write_text(data, encoding="utf-8")

    def cancel():
        raise RuntimeError("cancel")

    with pytest.raises(RuntimeError, match="cancel"):
        engine.ingest_local_layers({"plots": f}, PID, before_commit=cancel)
    assert db.execute("SELECT * FROM plot_massing_schemes ORDER BY plot_id").fetchall() == original
    assert db.execute("SELECT plot_id, ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall() == old
    assert not engine._table_exists(db, "plot_massing_archive")
    r = upload(client, "plots", data, "geojson")
    assert r.status_code == 200, r.text
    assert r.json()["result"]["archived_schemes"] == 3
    assert db.execute("SELECT * FROM plot_massing_schemes").fetchall() == [original[0]]
    assert db.execute("SELECT plot_id,old_geometry_wkb FROM plot_massing_archive ORDER BY plot_id").fetchall() == old[1:]
    assert upload(client, "plots", data, "geojson").json()["result"]["archived_schemes"] == 0


def test_small_seed_plot_extents_and_geodesic_measurements(project):
    _, _, db = project
    areas = db.execute("SELECT shape_area, ST_AsWKB(geom) FROM plots").fetchall()
    geod = Geod(ellps="WGS84")
    assert len(areas) == 4
    for area, blob in areas:
        parcel = from_wkb(blob)
        assert box(*SCOPE).covers(parcel)
        assert 0 < area < 300
        assert area == pytest.approx(abs(geod.geometry_area_perimeter(parcel)[0]), abs=0.01)


def test_road_lengths_and_missing_names(project):
    client, _, db = project
    a = LineString([(-122.68, 45.52), (-122.67, 45.52)])
    b = MultiLineString([[(110, 55), (110, 55.01)], [(110.02, 55), (110.01, 55.03)]])
    r = upload(client, "roads", features((a, {"name": " "}), (b, {"name": "规划道路"})), "geojson")
    assert r.status_code == 200, r.text
    rows = db.execute("SELECT name, length_m FROM roads ORDER BY road_id").fetchall()
    assert [row[0] for row in rows] == ["未命名道路", "规划道路"]
    geod = Geod(ellps="WGS84")
    assert [row[1] for row in rows] == pytest.approx([geod.geometry_length(g) for g in (a, b)], abs=0.01)
