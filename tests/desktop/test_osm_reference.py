"""Only synthetic project rows and a stub Overpass transport; never contact a live service."""
import hashlib
import json
from threading import Event
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import requests
from shapely.geometry import LineString, MultiPolygon, Polygon, box, shape

from desktop.backend import osm_reference as ref
from desktop.backend.job_manager import JobManager
from desktop.backend.routers import site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

URL = "/api/v1/assets"
AUTH = {"X-UD-Token": "synthetic"}


def xy(x, y):
    return 1+x/1000, 2+y/1000


def rect(x, y, X, Y):
    return box(*xy(x, y), *xy(X, Y))


MAIN = Polygon([xy(x, y) for x, y in [(0, 0), (10, 0), (10, 5), (5, 5), (5, 10), (0, 10), (0, 0)]],
               [list(rect(1, 1, 3, 3).exterior.coords)])
SITE = MultiPolygon([MAIN, rect(11, 0, 12, 1)])


def way(ident, geom, **tags):
    pts = geom.exterior.coords if geom.geom_type == "Polygon" else geom.coords
    return {"type": "way", "id": ident, "tags": tags, "geometry": [{"lon": x, "lat": y} for x, y in pts]}


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "synthetic")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    engine.create_project("qa", "参考测试")
    reg = engine._ensure_registry()
    reg["projects"]["other"] = {"project_id": "other"}
    reg["active_project_id"] = "qa"
    engine._write_registry(reg)
    db = engine._get_connection("qa")
    db.execute("INSERT INTO boundary(id,name,geom) VALUES (1, 'private', ST_GeomFromText(?))", [SITE.wkt])
    engine._normalize_geom_crs(db, "boundary")
    db.execute("INSERT INTO plots(plot_id,geom) VALUES (7, ST_MakeEnvelope(0,0,1,1))")
    rev = engine.get_project_viewport("qa")["fit_revision"]
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_boundary',?,0)",
               [json.dumps({"file": "private.geojson", "count": 1, "origin": "explicit_import", "revision": rev})])
    manager = JobManager(1)
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(ref, "get_job_manager", lambda: manager)
    monkeypatch.setattr(ref, "_pending", ref.OrderedDict())
    monkeypatch.setattr(ref, "_files", ref.OrderedDict())

    def forbidden(*args, **kw):
        pytest.fail("Never ingest / analyze / initialize / use unmocked network")

    for name in ("ingest_local_layers", "ingest_local_file", "_get_connection", "ensure_project_initialized"):
        monkeypatch.setattr(engine, name, forbidden)
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    calls, start, release = [], Event(), Event()
    release.set()
    data = {"elements": [
        way(1, rect(.1, .1, .9, .9), building="yes"),
        way(2, rect(1.2, 1.2, 2.8, 2.8), building="yes"),
        way(3, rect(4, 7, 6, 9), building="yes", height="30 ft"),
        way(4, rect(7, 7, 8, 8), building="yes"),
        way(5, rect(11.2, .2, 11.9, .8), **{"building": "yes", "building:levels": "6"}),
        way(6, LineString([xy(-1, 2), xy(11, 2)]), highway="residential"),
        way(7, LineString([xy(0, 0), xy(1, 0), xy(1, 1)]), building="yes"),
    ]}

    def fake_post(url, **kw):
        calls.append((url, kw))
        start.set()
        assert release.wait(4)
        class Reply:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def iter_content(self, chunk): yield json.dumps(data).encode()
        return Reply()

    monkeypatch.setattr(requests, "post", fake_post)
    app = FastAPI()

    @app.middleware("http")
    async def active(request, call_next):
        with bind_project("qa"):
            return await call_next(request)

    app.include_router(site_assets.router)
    try:
        with TestClient(app) as client:
            selection = {"project_id": "qa", "revision": rev, "layers": ["buildings", "roads"]}

            def post(body, url="/ingest/osm", headers=AUTH):
                return client.post(URL + url, json=body, headers=headers)

            def confirm():
                check = post(selection, "/osm/preflight")
                assert check.status_code == 200, check.text
                plan = check.json()
                assert plan.pop("endpoint") == ref.ENDPOINT
                return {**plan, "allow_bbox_transfer": True}

            def wait(jid):
                manager._futures[jid].result(8)
                return manager.get_job(jid)

            def download(jid, req, layer="buildings", headers=AUTH, **kw):
                params = {k: req[k] for k in ("project_id", "revision", "project_version")}
                return client.get(URL+f"/osm/reference/{jid}/{layer}", params={**params, **kw}, headers=headers)
            yield SimpleNamespace(post=post, confirm=confirm, download=download, wait=wait, selection=selection,
                                  db=db, engine=engine, manager=manager, calls=calls, reg=reg, data=data,
                                  start=start, release=release)
    finally:
        release.set()
        manager._executor.shutdown()
        db.close()


def test_exact_scope_clipped_files_and_no_writes(qa):
    def state():
        return [qa.db.execute(f"SELECT * FROM {table}").fetchall()
                for table in ("boundary", "plots", "buildings", "roads", "stage_bus")] + [
                    qa.engine.get_project_version("qa"), qa.engine.registry_path.read_bytes()]
    before = state()
    plan = qa.confirm()
    assert not qa.calls
    assert plan["bbox"] == ["1.000000", "2.000000", "1.012000", "2.010000"]
    submit = qa.post(plan).json()
    assert submit["status"] == "submitted"
    jid = submit["job_id"]
    job = qa.wait(jid)
    assert job["status"] == "succeeded", job
    assert job["result"]["counts"] == {"buildings": 3, "roads": 1} and job["result"]["skipped"] == 1
    assert "geometry" not in json.dumps(job) and not job["output_path"]
    assert qa.download(jid, plan, headers={}).status_code == 401
    assert qa.download(jid, plan, project_id="other").status_code == 409
    assert qa.download(jid, plan, project_version=999).status_code == 409
    assert qa.download(jid, plan, "boundary").status_code == 422
    for layer in plan["layers"]:
        res = qa.download(jid, plan, layer)
        assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
        assert res.headers["content-disposition"] == f'attachment; filename="osm_{layer}_{jid}.geojson"'
        assert job["result"]["files"][layer] == {"bytes": len(res.content), "sha256": hashlib.sha256(res.content).hexdigest()}
        items = res.json()["features"]
        assert all(SITE.covers(shape(row["geometry"])) for row in items)
        if layer == "buildings":
            a, b, c = [item["properties"] for item in items]
            assert [a["osm_way_id"], b["osm_way_id"], c["osm_way_id"]] == ["1", "3", "5"]
            assert a["height_m"] is a["floor_count"] is c["height_m"] is b["floor_count"] is None
            assert b["height_m"] == 9.144 and b["clipped"] and c["floor_count"] == 6
        else:
            assert shape(items[0]["geometry"]).geom_type == "MultiLineString"
    assert len(qa.calls) == 1
    url, kw = qa.calls[0]
    assert url == ref.ENDPOINT and kw["allow_redirects"] is False
    data = kw["data"]["data"]
    assert "(2.000000,1.000000,2.010000,1.012000)" in data and "private" not in data and "landuse" not in data
    assert qa.post(plan).status_code == 409 and state() == before
    qa.engine._bump_version("qa")
    assert qa.download(jid, plan).status_code == 409


def test_consent_and_incomplete_scope(qa):
    assert qa.post(qa.selection, "/osm/preflight", {}).status_code == 401
    assert qa.post({"project_id": "qa", "place_name": "city"}).status_code == 422
    for change in ({"layers": ["roads", "roads"]}, {"layers": ["plots"]}, {"bbox": []}):
        assert qa.post({**qa.selection, **change}, "/osm/preflight").status_code == 422
    for change in ({"allow_bbox_transfer": False}, {"bbox": ["0"]*4}, {"layers": ["roads"]}, {"project_id": "other"}):
        assert qa.post({**qa.confirm(), **change}).status_code == 409
    qa.db.execute("DELETE FROM stage_bus")
    assert qa.post(qa.selection, "/osm/preflight").status_code == 409
    qa.db.execute("DELETE FROM boundary")
    assert qa.post(qa.selection, "/osm/preflight").status_code == 404
    assert not qa.calls


@pytest.mark.parametrize("reason", ["project", "revision", "version", "cancel", "empty", "truncated", "limit"])
def test_rejects_stale_failed_or_incomplete_jobs(qa, reason, monkeypatch):
    plan = qa.confirm()
    qa.release.clear()
    jid = qa.post(plan).json()["job_id"]
    assert qa.start.wait(3)
    try:
        if reason == "project":
            qa.reg["active_project_id"] = "other"
            qa.engine._write_registry(qa.reg)
        elif reason == "revision":
            qa.db.execute("UPDATE boundary SET geom=ST_MakeEnvelope(1,2,1.012,2.01)")
        elif reason == "version":
            qa.engine._bump_version("qa")
        elif reason == "cancel":
            assert qa.manager.cancel_job(jid)
        elif reason == "empty":
            qa.data["elements"] = []
        elif reason == "truncated":
            qa.data["remark"] = "timed out"
        elif reason == "limit":
            monkeypatch.setattr(ref, "MAX_RESPONSE", 10)
    finally:
        qa.release.set()
    job = qa.wait(jid)
    assert job["status"] == ("cancelled" if reason == "cancel" else "failed")
    assert not job["result"] and qa.download(jid, plan).status_code == 410
    assert len(qa.calls) == 1 and not ref._files



def test_single_layer_files_and_expiry(qa, monkeypatch):
    now = [10]
    monkeypatch.setattr(ref, "monotonic", lambda: now[0])
    qa.selection["layers"] = ["roads"]
    plan = qa.confirm()
    now[0] += 181
    assert qa.post(plan).status_code == 409 and not qa.calls
    plan = qa.confirm()
    jid = qa.post(plan).json()["job_id"]
    job = qa.wait(jid)
    assert job["status"] == "succeeded" and job["result"]["counts"] == {"roads": 1}
    assert "building" not in qa.calls[0][1]["data"]["data"]
    assert qa.download(jid, plan, "buildings").status_code == 404
    assert qa.download(jid, plan, "roads").status_code == 200
    now[0] += 601
    assert qa.download(jid, plan, "roads").status_code == 410


def test_recheck_before_queued_job_transmits(qa):
    plan = qa.confirm()
    qa.release.clear()
    previous = qa.manager._executor.submit(qa.release.wait, 8)
    try:
        jid = qa.post(plan).json()["job_id"]
        qa.reg["active_project_id"] = "other"
        qa.engine._write_registry(qa.reg)
    finally:
        qa.release.set()
    assert previous.result(3)
    assert qa.wait(jid)["status"] == "failed" and not qa.calls and not ref._files


def test_legacy_unknown_or_outdated_sources_never_authorize_osm(qa):
    basic = {"file": "private.geojson", "count": 1}
    for payload in (
        basic, {**basic, "origin": "explicit_import"},
        {**basic, "origin": "unknown", "revision": qa.selection["revision"]},
        {**basic, "origin": "explicit_import", "revision": "1" * 32},
    ):
        qa.db.execute("UPDATE stage_bus SET payload_json=? WHERE stage_code='00' AND key='layer_source_boundary'",
                      [json.dumps(payload)])
        result = qa.post(qa.selection, "/osm/preflight")
        assert result.status_code == 409 and "重新导入" in result.json()["detail"]
    assert not qa.calls
