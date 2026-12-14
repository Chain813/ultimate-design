"""Isolated synthetic DuckDB workspaces; no installed app, GIS extension or network."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from secrets import token_hex
from types import SimpleNamespace

import duckdb
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend import project_layer_settings as model
from desktop.backend.routers import project_layers as api
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

URL = "/api/v1/project-layers"


@pytest.fixture()
def qa(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    session = token_hex(16)
    monkeypatch.setenv("UD_SESSION_TOKEN", session)
    root = tmp_path / "projects"
    engine = spatial.SpatialEngineV2(root)
    reg = engine._ensure_registry()
    for name, count in [("north", 48), ("south", 7)]:
        reg["projects"][name] = {"project_id": name}
        (root / name).mkdir()
        with duckdb.connect(str(root / name / "workspace.duckdb")) as db:
            db.execute("CREATE TABLE buildings AS SELECT range AS geom FROM range(?)", [count])
            db.execute("CREATE TABLE plots (plot_id INTEGER)")
            db.execute("CREATE TABLE road_syntax_v2 AS SELECT 72 AS score")
            db.execute("CREATE TABLE stage_bus AS SELECT 'keep' AS analysis")
            db.execute("CREATE VIEW water AS SELECT 9 AS not_a_source")
    reg["active_project_id"] = "north"
    engine._write_registry(reg)
    state = SimpleNamespace(engine=engine, root=root, bound="north")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: state.engine)
    # Any code path that tries to seed GIS, import, or initialize the spatial extension is invalid.
    def forbidden(*args, **kwargs):
        pytest.fail("A style API must not open or initialize the GIS engine")
    monkeypatch.setattr(spatial.SpatialEngineV2, "_get_connection", forbidden)
    monkeypatch.setattr(spatial.SpatialEngineV2, "ensure_project_initialized", forbidden)
    app = FastAPI()

    @app.middleware("http")
    async def bind_request(request, call_next):
        with bind_project(state.bound):
            return await call_next(request)

    app.include_router(api.router)
    with TestClient(app) as client:
        state.client = client
        state.auth = {"X-UD-Token": session}
        yield state
    for conn in state.engine._connections.values():
        conn.close()


def get(qa, pid="north"):
    return qa.client.get(URL, params={"project_id": pid}, headers=qa.auth)


def put(qa, payload):
    return qa.client.post(URL, json=payload, headers=qa.auth)


def changes(qa, pid="north"):
    doc = get(qa, pid).json()
    doc.pop("sources")
    a, b = doc["layers"][:2]
    a["order"], b["order"] = b["order"], a["order"]
    a.update(visible=False, color="#dE1122", opacity=0.35)
    return doc


def files(directory: Path):
    return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}


def test_auth_and_source_counts_are_read_only(qa):
    folder = qa.root / "north"
    before = files(folder)
    assert qa.client.get(URL, params={"project_id": "north"}).status_code == 401
    assert qa.client.post(URL, json=changes(qa)).status_code == 401
    doc = get(qa).json()
    assert doc["revision"] == 0 and len(doc["layers"]) == 11
    assert all(item["color"] is None and item["opacity"] == 1 for item in doc["layers"])
    assert {item["id"] for item in doc["layers"] if not item["visible"]} == {"gvi", "poi", "traffic"}
    sources = doc.pop("sources")
    assert {v["source_key"] for v in sources.values()} == spatial.SUPPORTED_MVT_LAYERS | {"poi", "gvi", "traffic"}
    assert sources["buildings"]["record_count"] == 48
    assert sources["syntax"] == {"source_key": "road_syntax_v2", "status": "loaded", "record_count": 1}
    assert sources["plots"]["status"] == "empty" and sources["plots"]["record_count"] == 0
    for k in ("roads", "water", "gvi"):
        assert sources[k]["status"] == "missing" and sources[k]["record_count"] is None
    assert files(folder) == before


def test_restart_isolation_cas_and_unchanged_geometry_and_stage_bus(qa):
    src = qa.root / "north" / "workspace.duckdb"
    original = src.read_bytes()
    payload = changes(qa)
    saved = put(qa, payload)
    assert saved.status_code == 200, saved.text
    doc = saved.json()
    assert doc["revision"] == 1 and doc["layers"][1] == payload["layers"][0]
    assert put(qa, payload).status_code == 409
    qa.engine = spatial.SpatialEngineV2(qa.root)
    assert get(qa).json() == doc
    reg = qa.engine._ensure_registry()
    reg["active_project_id"] = "south"
    qa.engine._write_registry(reg)
    assert get(qa).status_code == put(qa, payload).status_code == 409  # north request still bound
    assert get(qa, "south").status_code == 409
    qa.bound = "south"
    other = get(qa, "south").json()
    assert other["sources"]["buildings"]["record_count"] == 7
    assert other["revision"] == 0 and other["layers"][0]["id"] == "boundary"
    second = changes(qa, "south")
    second["layers"][0]["color"] = "#23ab76"
    assert put(qa, second).json()["revision"] == 1
    reg["active_project_id"] = qa.bound = "north"
    qa.engine._write_registry(reg)
    assert get(qa).json() == doc
    new = changes(qa)
    assert put(qa, new).json()["revision"] == 2
    assert put(qa, new).status_code == 409
    assert src.read_bytes() == original and not qa.engine._project_versions
    with duckdb.connect(str(src), read_only=True) as db:
        assert db.execute("SELECT sum(geom) FROM buildings").fetchone() == (1128,)
        assert db.execute("SELECT * FROM stage_bus").fetchone() == ("keep",)


def test_live_counts_and_simultaneous_writers(qa):
    db = duckdb.connect(":memory:")
    qa.engine._connections["north"] = db
    db.execute("CREATE TABLE buildings AS SELECT 1 AS geom")
    db.execute("SELECT 42")
    assert get(qa).json()["sources"]["buildings"]["record_count"] == 1
    assert db.fetchone() == (42,)
    one = changes(qa)
    two = deepcopy(one)
    two["layers"][0]["opacity"] = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda data: put(qa, data), [one, two]))
    assert sorted(resp.status_code for resp in responses) == [200, 409]
    assert get(qa).json() == next(resp.json() for resp in responses if resp.status_code == 200)


@pytest.mark.parametrize(("key", "value"), [
    ("order", 1.5), ("order", 0), ("order", 11), ("id", "plots"), ("id", "nlp"),
    ("color", "url(https://invalid)"), ("color", "#fff"), ("opacity", 1.2), ("opacity", -1),
    ("opacity", "NaN"), ("opacity", True), ("visible", "false"), ("file_path", "../outside"),
])
def test_reject_invalid_style_without_initializing(qa, key, value):
    bad = changes(qa)
    bad["layers"][0][key] = value
    assert put(qa, bad).status_code == 422
    assert not (qa.root / "north" / model.SETTINGS_DB).exists()


def test_missing_stale_and_invalid_projects(qa):
    assert qa.client.get(URL, headers=qa.auth).status_code == 422
    for bad in ("../south", "D:\\bad", "north/other", " north", ""):
        assert get(qa, bad).status_code == 422
        assert put(qa, dict(changes(qa), project_id=bad)).status_code == 422
    assert get(qa, "unknown").status_code == 409
    doc = changes(qa)
    assert put(qa, dict(doc, revision=8)).status_code == 409
    assert put(qa, dict(doc, revision=False)).status_code == 422
    assert put(qa, dict(doc, layers=doc["layers"][:-1])).status_code == 422
    assert put(qa, dict(doc, sources={})).status_code == 422
    assert not (qa.root / "unknown").exists() and not (qa.root / "north" / model.SETTINGS_DB).exists()


def test_unopened_project_and_corrupt_settings_do_not_create_or_reset(qa):
    reg = qa.engine._ensure_registry()
    reg["active_project_id"] = qa.bound = spatial.DEFAULT_PROJECT_ID
    qa.engine._write_registry(reg)
    blank = get(qa, qa.bound).json()
    assert blank["revision"] == 0 and all(row["status"] == "unknown" for row in blank["sources"].values())
    assert not (qa.root / qa.bound).exists()
    reg["active_project_id"] = qa.bound = "north"
    qa.engine._write_registry(reg)
    request = changes(qa)
    path = qa.root / qa.bound / model.SETTINGS_DB
    broken = b"broken layer settings must survive"
    path.write_bytes(broken)
    assert get(qa).status_code == put(qa, request).status_code == 503
    assert path.read_bytes() == broken


def test_linked_storage_fails_closed(qa):
    request = changes(qa)
    assert put(qa, request).status_code == 200
    path = qa.root / "north" / model.SETTINGS_DB
    other = qa.root / "south" / model.SETTINGS_DB
    original = path.read_bytes()
    other.hardlink_to(path)
    assert get(qa).status_code == 503
    reg = qa.engine._ensure_registry()
    reg["active_project_id"] = qa.bound = "south"
    qa.engine._write_registry(reg)
    assert get(qa, "south").status_code == 503
    assert other.read_bytes() == path.read_bytes() == original


def test_settings_moved_from_different_owner_are_not_adopted(qa):
    assert put(qa, changes(qa)).status_code == 200
    saved = (qa.root / "north" / model.SETTINGS_DB).read_bytes()
    reg = qa.engine._ensure_registry()
    reg["active_project_id"] = qa.bound = "south"
    qa.engine._write_registry(reg)
    request = changes(qa, "south")
    path = qa.root / "south" / model.SETTINGS_DB
    path.write_bytes(saved)
    assert get(qa, "south").status_code == put(qa, request).status_code == 503
    assert path.read_bytes() == saved


def test_first_explicit_default_save_overrides_presets_but_later_equal_save_is_a_noop(qa):
    initial = get(qa).json()
    initial.pop("sources")
    assert initial["revision"] == 0
    first = put(qa, initial)
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == 1 and first.json()["layers"] == initial["layers"]
    assert put(qa, initial).status_code == 409
    qa.engine = spatial.SpatialEngineV2(qa.root)
    restored = get(qa).json()
    assert restored == first.json()
    restored.pop("sources")
    assert put(qa, restored).json()["revision"] == 1
    assert get(qa).json() == first.json()
