"""Real local HTTP create/switch, temporary stores only; no downloaded basemaps."""
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop.backend.routers import system
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import get_active_project_id, set_active_project_id

URL = "/api/v1/system/projects"
INDEX = "/api/v1/system/project-locations"
SC = {"province_code": "510000"}
CD = {**SC, "city_id": "1815286"}


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    previous = get_active_project_id()
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    app = FastAPI()
    app.include_router(system.router)
    try:
        with TestClient(app) as client:
            yield client, engine
    finally:
        set_active_project_id(previous)
        for conn in engine._connections.values():
            conn.close()


def test_local_navigation_index(workspace, monkeypatch):
    client, engine = workspace
    before = engine.registry_path.read_bytes()
    result = client.get(INDEX)
    assert result.status_code == 200
    data = result.json()
    provinces = {p["code"]: p for p in data["provinces"]}
    assert len(provinces) == 34 and provinces["510000"]["name"] == "四川省"
    assert {"id": "1815286", "name": "成都市"} in provinces["510000"]["cities"]
    assert {"id": "1795565", "name": "深圳市"} in provinces["440000"]["cities"]
    assert len({c["id"] for p in provinces.values() for c in p["cities"]}) == 31
    from src.config.project_locations import project_location

    for code, province in provinces.items():
        for option in [{}] + [{"city_id": c["id"]} for c in province["cities"]]:
            nav = project_location({"province_code": code, **option})
            lon, lat = nav["nav_center"]
            assert 73 <= lon <= 135 and 18 <= lat <= 54 and 1 <= nav["nav_zoom"] <= 12
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture-only")
    assert client.get(INDEX).status_code == 401
    assert engine.registry_path.read_bytes() == before


def test_province_only_creates_no_geometry(workspace):
    client, engine = workspace
    result = client.post(URL, json={"name": "测试", "location": SC}).json()
    pid, view = result["project_id"], result["viewport"]
    assert result["active_project_id"] == view["project_id"] == pid
    assert view["fit_source"] == "empty" and view["nav_center"] == [102.66667, 30.5]
    assert all(view[k] is None for k in ("center", "longitude", "latitude", "solar_coeff", "fit_bbox", "bbox"))
    assert result["project"]["city"] == "四川省" and "bbox" not in result["project"]
    assert result["project"]["location"]["province_code"] == "510000"
    db = engine._get_connection(pid)
    for table in ("boundary", "plots", "buildings", "roads", "landuse", "stage_bus"):
        assert engine._table_count(db, table) == 0
    assert client.post(URL, json={"project_id": pid.upper(), "location": CD}).status_code == 409
    assert engine.get_project_viewport(pid)["nav_center"] == view["nav_center"]


def test_city_navigation_yields_to_real_data(workspace, monkeypatch):
    client, engine = workspace
    monkeypatch.setattr(system, "time", Mock(time=lambda: 1111.0))
    first, second = [client.post(URL, json={"name": "同名", "location": CD}).json() for _ in range(2)]
    assert first["project_id"] != second["project_id"]
    assert first["project"]["city"] == "成都市"
    assert first["viewport"]["nav_center"] == [104.06667, 30.66667]
    pid = first["project_id"]
    db = engine._get_connection(pid)
    db.execute("INSERT INTO poi(geom) VALUES (ST_Point(99, 25))")
    view = client.post(f"{URL}/{pid}/switch").json()["viewport"]
    assert view["center"] == [99, 25] and "nav_center" not in view
    db.execute("INSERT INTO boundary(geom) VALUES (ST_MakeEnvelope(110,31,111,32))")
    view = engine.get_project_viewport(pid)
    assert view["fit_source"] == "boundary" and view["bbox"] == [110, 31, 111, 32]
    assert "nav_center" not in view
    assert engine.get_project_viewport(second["project_id"])["fit_source"] == "empty"


def test_manual_label_is_not_geocoded(workspace):
    client, _ = workspace
    data = client.post(URL, json={"city": "其他城市", "location": SC}).json()
    assert data["project"]["city"] == "其他城市"
    assert data["viewport"]["nav_center"] == [102.66667, 30.5]
    assert "city_id" not in data["project"]["location"]
    blank = client.post(URL, json={"city": "长春市"}).json()
    assert blank["viewport"]["fit_source"] == "empty" and "nav_center" not in blank["viewport"]


@pytest.mark.parametrize("payload", [
    {"location": {}}, {"location": {"province_code": "51"}},
    {"location": {**SC, "city_id": "1795565"}}, {"location": {**SC, "nav_center": [5, 6]}},
    {"location": CD, "bbox": [1, 2, 3, 4]}, {"location": SC, "clone_default": True},
    {"location": SC, "preset_id": "beijing_baitasi"}, {"clone_default": "false"},
    {"preset_id": "unknown"},
])
def test_ambiguous_or_invalid_inputs_cannot_write(workspace, monkeypatch, payload):
    client, engine = workspace
    before = engine.registry_path.read_bytes()
    monkeypatch.setattr(engine, "ensure_project_initialized", Mock(side_effect=AssertionError))
    assert client.post(URL, json=payload).status_code == 422
    assert engine.registry_path.read_bytes() == before


def test_explicit_teaching_presets_preserved(workspace, monkeypatch):
    client, engine = workspace
    data = client.post(URL, json={"preset_id": "beijing_baitasi"}).json()
    db = engine._get_connection(data["project_id"])
    assert engine._table_count(db, "boundary") == 1 and engine._table_count(db, "plots") == 4
    # Check explicit clone intent at the engine seam; do not load the real demo.
    create = Mock(return_value={"project_id": "clone"})
    monkeypatch.setattr(engine, "create_project", create)
    resp = client.post(URL, json={"preset_id": "changchun_default", "switch": False})
    assert resp.status_code == 200 and create.call_args.kwargs["clone_default"] is True
