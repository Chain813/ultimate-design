"""Temporary project registry and user-selected bytes only: no startup, import, network, or GIS writes."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop.backend import project_overlays as module
from desktop.backend.routers import project_overlays as api
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

URL = "/api/v1/project-overlays"
POINT = {"type": "Point", "coordinates": [0, 0]}
AUTH = {"X-UD-Token": "fixture"}


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "fixture")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    root = tmp_path / "projects"
    engine = spatial.SpatialEngineV2(root)
    registry = engine._ensure_registry()
    for key in ("a", "b"):
        registry["projects"][key] = {"project_id": key}
        (root / key).mkdir()
        for filename in ("workspace.duckdb", "layer-settings.duckdb"):
            (root / key / filename).write_bytes(b"do not touch")
    registry["active_project_id"] = "a"
    engine._write_registry(registry)
    state = SimpleNamespace(root=root, engine=engine, key="a")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: state.engine)

    def fail(*args, **kwargs):
        pytest.fail("Overlay APIs must not initialize the GIS engine")

    for name in ("_get_connection", "ensure_project_initialized"):
        monkeypatch.setattr(spatial.SpatialEngineV2, name, fail)
    app = FastAPI()

    @app.middleware("http")
    async def project(request, call_next):
        with bind_project(state.key):
            return await call_next(request)

    app.include_router(api.router)
    with TestClient(app) as state.client:
        yield state
    for key in ("a", "b"):
        for filename in ("workspace.duckdb", "layer-settings.duckdb"):
            assert (root / key / filename).read_bytes() == b"do not touch"


def upload(qa, geo=POINT, rev=0, name="方案.geojson", pid="a", extra=None, auth=AUTH):
    raw = geo if isinstance(geo, bytes) else json.dumps(geo).encode()
    return qa.client.post(
        URL + "/upload",
        headers=auth,
        data={"revision": rev, "project_id": pid, **(extra or {})},
        files={"file": (name, raw, "application/geo+json")},
    )


def view(qa, pid="a"):
    return qa.client.get(URL, params={"project_id": pid}, headers=AUTH)


def content(qa, layer, rev, pid="a"):
    return qa.client.get(URL + "/" + layer, params={"project_id": pid, "revision": rev}, headers=AUTH)


def style(doc):
    return {
        **doc,
        "layers": [{k: row[k] for k in ("id", "visible", "order", "opacity", "color")} for row in doc["layers"]],
    }


def save(qa, doc):
    return qa.client.post(URL + "/styles", json=doc, headers=AUTH)


def test_auth_revisions_and_file_only(qa):
    assert qa.client.get(URL).status_code == upload(qa, auth={}).status_code == 401
    assert qa.client.post(URL + "/styles", json={}).status_code == 401
    assert view(qa).json() == {"project_id": "a", "revision": 0, "layers": []}
    assert view(qa, "../a").status_code == upload(qa, pid="../a").status_code == 422
    assert upload(qa, pid="b").status_code == upload(qa, rev=1).status_code == 409
    assert upload(qa, rev="1.0").status_code == 422
    for name in ("../file.geojson", "x.shp", "bundle.zip", "map.gpkg", "https://invalid/x.json", "bad\u202efile.json"):
        assert upload(qa, name=name).status_code == 422
    assert upload(qa, extra={"path": "x.geojson"}).status_code == 422
    assert qa.client.post(URL + "/upload", json={"url": "https://invalid"}, headers=AUTH).status_code == 415
    assert not (qa.root / "a" / module.DB).exists()


def test_real_content_restart_style_and_isolation(qa):
    polygon = [[[1, 1], [5, 1], [5, 5], [1, 5], [1, 1]], [[2, 2], [2, 3], [3, 3], [3, 2], [2, 2]]]
    geo = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "features": [
            {
                "type": "Feature",
                "id": 0,
                "properties": {"name": "A", "score": 0},
                "geometry": {"type": "Polygon", "coordinates": polygon},
            },
            {"type": "Feature", "properties": None, "geometry": POINT},
        ],
    }
    first = upload(qa, geo).json()
    a = first["layers"][0]
    assert a["name"] == "方案.geojson" and a["feature_count"] == 2 and a["bbox"] == [0, 0, 5, 5]
    assert sorted(a["geometry_types"]) == ["Point", "Polygon"] and a["order"] == 0
    assert "geojson" not in a and first["revision"] == 1
    before = content(qa, a["id"], 1).json()
    assert before["geojson"]["features"][0] == geo["features"][0]
    assert "crs" not in before["geojson"]
    second = upload(qa, rev=1).json()
    b = second["layers"][0]
    assert b["id"] != a["id"] and b["name"] == a["name"]
    assert content(qa, a["id"], 1).status_code == upload(qa, rev=1).status_code == 409
    new = style(second)
    new["layers"][1].update(order=0, visible=False, opacity=0, color="#109abc")
    new["layers"][0]["order"] = 1
    changed = save(qa, new).json()
    assert changed["revision"] == 3 and changed["layers"][0]["id"] == a["id"]
    assert changed["layers"][0]["opacity"] == 0 and not changed["layers"][0]["visible"]
    assert save(qa, new).status_code == 409
    assert save(qa, style(changed)).json() == changed
    assert content(qa, a["id"], 3).json()["geojson"] == before["geojson"]
    qa.engine = spatial.SpatialEngineV2(qa.root)
    assert view(qa).json() == changed
    registry = qa.engine._ensure_registry()
    registry["active_project_id"] = "b"
    qa.engine._write_registry(registry)
    assert view(qa).status_code == view(qa, "b").status_code == 409
    assert content(qa, a["id"], 3).status_code == save(qa, style(changed)).status_code == 409
    qa.key = "b"
    assert view(qa, "b").json()["layers"] == []
    assert content(qa, a["id"], 0, "b").status_code == 404


@pytest.mark.parametrize(
    "geo",
    [
        b"",
        b"not json",
        b'{"type":"Point","type":"Point","coordinates":[0,0]}',
        b'{"type":"Point","coordinates":[NaN,0]}',
        b'{"type":"Point","coordinates":[1e900,0]}',
        {"type": "GeometryCollection", "geometries": [POINT]},
        {"type": "FeatureCollection", "features": []},
        {"type": "Feature", "geometry": None},
        {"type": "Feature", "geometry": POINT, "properties": {"__proto__": "x"}},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1]]]},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]},
        {"type": "LineString", "coordinates": [[1, 1], [1, 1]]},
        *[dict(POINT, coordinates=v) for v in [[-181, 0], [0, 91], [0, 0, 1], [True, 0], ["0", 0], None]],
        dict(POINT, crs={"type": "name", "properties": {"name": "EPSG:3857"}}),
        {"type": "Feature", "geometry": dict(POINT, crs={"type": "link", "properties": {"href": "https://invalid"}})},
    ],
)
def test_malformed_features_never_create_a_store(qa, geo):
    assert upload(qa, geo).status_code == 422
    assert not (qa.root / "a" / module.DB).exists()


def test_quota_and_whole_file_validation(qa, monkeypatch):
    assert upload(qa, b"x" * (4 * 1024 * 1024 + 1)).status_code == 413
    assert upload(qa, b"x" * (5 * 1024 * 1024)).status_code == 413
    feat = {"type": "Feature", "geometry": POINT, "properties": {}}
    assert upload(qa, {"type": "FeatureCollection", "features": [feat] * 5001}).status_code == 413
    assert upload(qa, {"type": "MultiPoint", "coordinates": [[0, 0]] * 100001}).status_code == 413
    assert upload(qa, {"type": "FeatureCollection", "features": [feat, {}]}).status_code == 422
    assert view(qa).json()["revision"] == 0
    monkeypatch.setattr(module, "MAX_LAYERS", 1)
    assert upload(qa, feat).status_code == 200
    assert upload(qa, rev=1).status_code == 413
    assert view(qa).json()["revision"] == 1


def test_concurrent_writers_and_bad_styles(qa):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: upload(qa), range(2)))
    assert sorted(response.status_code for response in results) == [200, 409]
    doc = view(qa).json()
    for key, val in (("order", 1), ("color", "url(x)"), ("opacity", False), ("visible", 1), ("name", "x")):
        request = style(doc)
        request["layers"][0][key] = val
        assert save(qa, request).status_code == 422
    request = style(doc)
    request["layers"][0]["id"] = "11111111-1111-4111-8111-111111111111"
    assert save(qa, request).status_code == 409
    assert view(qa).json() == doc


def test_linked_and_corrupt_store_fail_closed(qa):
    path = qa.root / "a" / module.DB
    source = qa.root / "b" / module.DB
    source.write_bytes(b"untouched")
    os.link(source, path)
    assert view(qa).status_code == upload(qa).status_code == 503
    path.unlink()
    path.write_bytes(b"damaged")
    assert view(qa).status_code == upload(qa).status_code == 503
    assert path.read_bytes() == b"damaged" and source.read_bytes() == b"untouched"


def test_all_supported_shapes_are_canonical_and_keep_axis_order():
    pt = [120, 30]
    line = [pt, [121, 31]]
    ring = [*line, [121, 30], pt]
    for kind, coords in (
        ("Point", pt),
        ("MultiPoint", line),
        ("LineString", line),
        ("MultiLineString", [line]),
        ("Polygon", [ring]),
        ("MultiPolygon", [[ring]]),
    ):
        geo = {"type": kind, "coordinates": coords}
        row, body = module.prepare("map.json", json.dumps(geo).encode())
        assert json.loads(body)["features"][0]["geometry"] == geo
        assert row.geometry_types == [kind] and row.bbox[:2] == pt
