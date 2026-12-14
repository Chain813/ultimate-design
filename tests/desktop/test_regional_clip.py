"""Actual temporary DuckDB, GDAL and FastAPI. No real AOI, source path, provider or network."""
import hashlib
from io import BytesIO
import json
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyproj import Geod
import pyogrio
import pytest
from shapely.geometry import LineString, mapping

from desktop.backend import regional_clip as clip
from desktop.backend.routers import regional_clip as endpoint
from src.core.runtime_adapter import bind_project
from test_osm_reference import AUTH, SITE, qa, rect, xy  # noqa: F401


def layer(*items):
    return json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": mapping(geom), "properties": props} for geom, props in items
    ]}, ensure_ascii=False).encode()


INPUT = layer(
    (rect(.1, .1, .9, .9), {"name": "实测甲", "height_source": "measured", "height_m": 11.5, "floor_count": 4}),
    (rect(1.5, 1.5, 2.5, 2.5), {}),  # wholly in a hole
    (rect(4, 7, 6, 9), {"height_method": "shadow_geometry", "height_m": 12.0}),
    (rect(7, 7, 8, 8), {}),  # inside bbox, outside polygon and buffer
    (rect(11.2, .2, 11.8, .8), {"height_method": "default_fallback", "height_m": 9.6, "floor": 3}),
    (rect(-.8, .2, -.1, .8), {}),
)


@pytest.fixture()
def request_clip(qa):  # noqa: F811
    app = FastAPI()

    @app.middleware("http")
    async def active(request, call_next):
        with bind_project("qa"):
            return await call_next(request)

    app.include_router(endpoint.router)
    with TestClient(app) as client:
        def post(step="preview", raw=INPUT, token="", auth=AUTH, **override):
            params = dict(project_id="qa", revision=qa.selection["revision"], source="local",
                          role="buildings", format="geojson", buffer_m=100)
            return client.post("/api/v1/regional-clip/" + step, content=raw, params={**params, **override},
                               headers={**auth, "Content-Type": "application/octet-stream", "X-UD-Clip-Preview": token})
        yield post


def reopen(response, role, zone):
    assert response.status_code == 200, response.text[:160]
    assert response.headers["Cache-Control"] == "no-store"
    digest = hashlib.sha256(response.content).hexdigest()
    assert response.headers["Content-Disposition"] == f'attachment; filename="clip_{role}_{zone}_{digest}.zip"'
    with ZipFile(BytesIO(response.content)) as z:
        assert z.testzip() is None
        assert {f"{role}_{zone}." + ext for ext in ("shp", "shx", "dbf", "prj", "cpg")} == set(z.namelist())
        assert z.read(f"{role}_{zone}.cpg") == b"UTF-8"
    data = pyogrio.read_dataframe(BytesIO(response.content))
    assert data.crs.to_epsg() == 4326 and set(data.zone) == {zone}
    return data


def test_project_read_only_and_real_archives(qa, request_clip):  # noqa: F811
    def state():
        rows = [qa.db.execute(f"SELECT * FROM {table}").fetchall()
                for table in ("boundary", "plots", "buildings", "roads", "stage_bus")]
        return rows, qa.engine.get_project_version("qa"), qa.engine.registry_path.read_bytes()

    before = state()
    r = request_clip()
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["source_sha256"] == hashlib.sha256(INPUT).hexdigest()
    assert p["counts"] == {"core": 3, "halo": 2} and p["matched"] == 4 and p["split"] == 1
    assert p["heights"] == {"measured": 1, "remote": 1, "unknown": 2}
    assert p["source_count"] == 6 and p["coverage"] == "unknown" and p["license"] == "unknown"
    assert p["diagram"]["boundary"].count("Z") == 3 and p["diagram"]["ring"]
    token = p["preview_token"]
    core = reopen(request_clip("core", token=token), "buildings", "core")
    halo = reopen(request_clip("halo", token=token), "buildings", "halo")
    assert list(core.src_row) == [1, 3, 5] and list(halo.src_row) == [3, 6]
    assert core["name"][0] == "实测甲" and core.height_m[0] == 11.5 and core.floors[0] == 4
    assert core.height_m.isna()[2] and core.floors.isna()[2]
    assert core.h_kind.tolist() == ["measured", "remote", "unknown"]
    assert core.src_sha[0] == p["source_sha256"] and core.bound_rev[0] == p["revision"]
    assert all(SITE.covers(g) for g in core.geometry)
    assert all(SITE.intersection(g).area == 0 for g in halo.geometry)
    retry = reopen(request_clip("core", token=token), "buildings", "core")
    assert retry.geometry.geom_equals_exact(core.geometry, 0).all()
    assert before == state() and not qa.calls


def test_geodetic_buffer_holes_multipart_and_coincident_lines(request_clip):
    raw = layer((rect(-5, -5, 25, 25), {}))
    cfg = {"raw": raw, "role": "landuse"}
    t = request_clip(**cfg).json()["preview_token"]
    core = reopen(request_clip("core", token=t, **cfg), "landuse", "core").geometry[0]
    ring = reopen(request_clip("halo", token=t, **cfg), "landuse", "halo").geometry[0]
    assert core.equals(SITE) and ring.intersection(SITE).area == 0 and not ring.intersects(rect(1.3, 1.3, 2.3, 2.3))
    assert abs(Geod(ellps="WGS84").inv(1, 2, ring.bounds[0], 2)[2] - 100) < 1
    cfg = {"raw": layer((LineString([xy(-1, 0), xy(11, 0)]), {})), "role": "roads"}
    t = request_clip(**cfg).json()["preview_token"]
    a = reopen(request_clip("core", token=t, **cfg), "roads", "core")
    b = reopen(request_clip("halo", token=t, **cfg), "roads", "halo")
    assert a.geometry[0].length > 0 and a.geometry[0].intersection(b.geometry[0]).length == 0


def test_known_projection_and_manual_provenance(tmp_path, request_clip):
    from test_overlay_shapefile import archive, dataset

    raw = archive(dataset(tmp_path, rect(.1, .1, .9, .9), 3857))
    cfg = dict(format="shp", raw=raw, buffer_m=0, source_date="2026-03-01", source="osm", license="ODbL-1.0")
    p = request_clip(**cfg).json()
    assert p["source_epsg"] == 3857 and p["counts"] == {"core": 1, "halo": 0}
    data = reopen(request_clip("core", token=p["preview_token"], **cfg), "buildings", "core")
    assert data.src_epsg[0] == 3857 and data.src_date[0] == "2026-03-01"
    assert data.license[0] == "ODbL-1.0" and "OpenStreetMap" in data.credit[0]
    assert request_clip("halo", token=p["preview_token"], **cfg).status_code == 422


@pytest.mark.parametrize("when", ["project", "revision", "version", "restart", "during"])
def test_stale_rejected_even_after_encoding(qa, request_clip, monkeypatch, when):  # noqa: F811
    t = request_clip().json()["preview_token"]
    if when == "project":
        qa.reg["active_project_id"] = "other"
        qa.engine._write_registry(qa.reg)
    elif when == "revision":
        qa.db.execute("UPDATE boundary SET geom=ST_MakeEnvelope(1,2,1.012,2.01)")
    elif when == "version":
        qa.engine._bump_version("qa")
    elif when == "restart":
        monkeypatch.setattr(clip, "_KEY", b"other")
    else:
        encoder = clip.archive

        def delayed(*args):
            encoded = encoder(*args)
            qa.engine._bump_version("qa")
            return encoded
        monkeypatch.setattr(clip, "archive", delayed)
    r = request_clip("core", token=t)
    assert r.status_code == 409 and not r.content.startswith(b"PK")


def test_closed_limits_and_no_empty_or_changed_export(request_clip):
    assert request_clip(auth={}).status_code == 401
    assert request_clip(raw=b"x"*(clip.MAX_BYTES+1)).status_code == 413
    for invalid in [dict(role="roads"), dict(role="plots"), dict(buffer_m=-1), dict(buffer_m=1001),
                    dict(source_date="2024-02-31"), dict(path="../foo"), dict(format="shp"),
                    dict(raw=b"{}"), dict(source="osm"), dict(buffer_m="1.5")]:
        assert request_clip(**invalid).status_code == 422
    t = request_clip().json()["preview_token"]
    for invalid in [dict(raw=INPUT+b" "), dict(role="landuse"), dict(buffer_m=99), dict(source_date="2026-01-01")]:
        assert request_clip("core", token=t, **invalid).status_code == 409
    assert request_clip("core").status_code == 409
    raw = layer((rect(40, 40, 41, 41), {}))
    p = request_clip(raw=raw).json()
    assert p["matched"] == 0 and p["coverage"] == "unknown"
    assert request_clip("core", raw=raw, token=p["preview_token"]).status_code == 422


def test_independent_reader_rejects_changed_output(request_clip, monkeypatch):
    t = request_clip().json()["preview_token"]
    monkeypatch.setattr(clip, "_verify", lambda *_: (_ for _ in ()).throw(ValueError("synthetic mismatch")))
    assert request_clip("core", token=t).status_code == 503


def test_explicit_source_must_preserve_existing_credits(request_clip):
    raw = layer((rect(.1, .1, .8, .8), {"source": "© OpenStreetMap contributors", "src_date": "2024-02-23"}))
    assert request_clip(raw=raw).status_code == 422
    cfg = dict(source="osm", license="ODbL-1.0", raw=raw)
    assert request_clip(**cfg).status_code == 422
    assert request_clip(**cfg, source_date="2024-02-23").status_code == 200
    raw = layer((rect(.1, .1, .8, .8), {"license": "CC-BY-NC-4.0"}))
    assert request_clip(raw=raw).status_code == 422


def test_height_is_not_level_or_default():
    assert clip._height({"height_m": 30, "height_method": "city62_floor", "floor": 9}, False) == {
        "height_m": 30, "h_kind": "estimated", "floors": None}
    assert clip._height({"height": "30 ft", "building:levels": "6"}, True) == {
        "height_m": 9.144, "h_kind": "osm", "floors": 6}
    assert clip._height({"height_m": 2.5}, False)["h_kind"] == "field"
    assert clip._height({"height": "18", "floor_count": 6}, False) == {
        "height_m": None, "h_kind": "unknown", "floors": 6}
