"""Authenticated Stage 15 snapshots: local geometry, real PNGs, no network or real providers."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from secrets import token_hex
from types import SimpleNamespace
from unittest.mock import Mock

import duckdb
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from desktop.backend.deps import verify_session_token
from desktop.backend.routers import detail_aigc as api, project_layers
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project

URL = "/api/v1/aigc/stage15/"
LAYERS = "/api/v1/project-layers"
MASK = dict(boundary=True, buildings=True, roads=True, water=True)


@pytest.fixture()
def qa(tmp_path, monkeypatch, request):
    handoff = request.node.name.startswith("test_handoff_")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    session = token_hex(16)
    monkeypatch.setenv("UD_SESSION_TOKEN", session)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    reg = engine._ensure_registry()
    for key in ("north", "south"):
        (engine.projects_root / key).mkdir()
        reg["projects"][key] = {"project_id": key}
    reg["active_project_id"] = "north"
    engine._write_registry(reg)
    storage = str(engine.projects_root / "north/workspace.duckdb") if handoff else ":memory:"
    db = duckdb.connect(storage, config={"autoinstall_known_extensions": "false", "threads": "1"})
    db.execute("LOAD spatial")
    engine._ensure_empty_schema(db, tmp_path)
    db.execute("""
        INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom)
          VALUES (0,0,.01,.01,ST_MakeEnvelope(0,0,.01,.01));
        INSERT INTO plots (plot_id,name,min_lon,min_lat,max_lon,max_lat,geom)
          VALUES (1,'QA',0,0,.01,.01,ST_MakeEnvelope(0,0,.01,.01));
        INSERT INTO buildings (bldg_id,height_m,min_lon,min_lat,max_lon,max_lat,geom)
          VALUES (1,15,.002,.002,.003,.003,ST_MakeEnvelope(.002,.002,.003,.003));
        INSERT INTO roads (road_id,fclass,min_lon,min_lat,max_lon,max_lat,geom)
          VALUES (1,'main',0,0,.01,.01,ST_GeomFromText('LINESTRING (0 0,.01 .01)'));
        INSERT INTO water (water_id,fclass,min_lon,min_lat,max_lon,max_lat,geom)
          VALUES (1,'lake',.004,.004,.006,.006,ST_MakeEnvelope(.004,.004,.006,.006));
        CREATE TABLE fused_mvt_buildings AS SELECT * FROM buildings;
        INSERT INTO fused_mvt_buildings (bldg_id,height_m,min_lon,min_lat,max_lon,max_lat,geom)
          VALUES (2,30,.006,.007,.007,.008,ST_MakeEnvelope(.006,.007,.007,.008));
    """)
    engine._connections["north"] = db
    monkeypatch.setattr(engine, "_get_connection", lambda _: db)
    monkeypatch.setattr(engine, "ensure_project_initialized", lambda _: {"tables": {}})
    state = SimpleNamespace(engine=engine, db=db, jobs=Mock(), provider=Mock(), project="north",
                            sd=Mock(return_value={"online": False}), ready=Mock(return_value=True))
    state.jobs.submit_job.return_value = {"job_id": "test-only"}
    state.provider.return_value.generate.return_value = SimpleNamespace(
        image=Image.new("RGB", (8, 8)), metadata={}, model="mock", interaction_id="fake",
        aspect_ratio="1:1", image_size="1K", latency_ms=1)
    monkeypatch.setattr(api, "get_writable_output_dir", lambda: tmp_path / "output")
    monkeypatch.setattr(api, "get_effective_setting", lambda key, default=None: default)
    monkeypatch.setattr(api, "resolve_project_plot", lambda *args: ({"name": "QA"}, []))
    monkeypatch.setattr(api, "_resolve_target_plot_and_candidates", lambda: ({"name": "QA"}, []))
    if handoff:
        monkeypatch.setattr(api, "uses_demo_site", lambda: False)
    else:
        monkeypatch.setattr(api, "_scan_aigc_gallery_and_basemaps", lambda: ([], []))
    monkeypatch.setattr(api, "save_stage_output", Mock())
    monkeypatch.setattr(api, "get_job_manager", lambda: state.jobs)
    monkeypatch.setattr(api, "GeminiImageEngine", state.provider)
    monkeypatch.setattr(api, "is_gemini_image_configured", state.ready)
    monkeypatch.setattr(api, "_check_sd_webui_status", state.sd)
    app = FastAPI()

    @app.middleware("http")
    async def bind_current(request, call_next):
        with bind_project(state.project):
            return await call_next(request)

    app.include_router(api.router, dependencies=[Depends(verify_session_token)])
    app.include_router(project_layers.router)
    try:
        with TestClient(app, headers={"X-UD-Token": session}) as client:
            state.client = client
            yield state
    finally:
        db.close()


def options(**mask):
    return {"revision": 0, "include_osm_context": False, "overrides": {**MASK, **mask}}


def preview(qa, **fields):
    data = {"project_id": "north", "control_mode": "white_model", "view_preset": "custom_az-41_p54",
            "width": 384, "height": 384, "scope": "plot", "plot_id": "1", "target_plot_name": "QA",
            "scene": options(), **fields}
    response = qa.client.post(URL + "depth-preview", json=data)
    assert response.status_code == 200, response.text
    return response.json()


def request_for(p):
    scene = p["scene"]
    return {"project_id": p["project_id"], "provider": "gemini", "generation_mode": "gis_guided",
            "width": p["width"], "height": p["height"], "control_mode": p["control_mode"],
            "base_scope": p["scope"], "base_plot_id": p["plot_id"], "target_plot_name": p["plot_name"],
            "view_preset": p["view_preset"], "prompt": "QA", "aspect_ratio": "1:1",
            "scene": {k: scene[k] for k in ("revision", "include_osm_context", "overrides")},
            "preview_token": scene["token"]}


def submit(qa, data):
    return qa.client.post(URL + "render", json=data)


def untouched(qa):
    for mock in (qa.provider, qa.ready, qa.sd, qa.jobs.submit_job, api.save_stage_output):
        mock.assert_not_called()


def test_auth_capability_plan_sources_and_read_only_masks(qa):
    assert qa.client.get(URL + "plan-context", headers={"X-UD-Token": "wrong"}).status_code == 401
    assert qa.client.get(URL + "config").json()["scene_spec_version"] == 1
    assert qa.client.get(URL + "plan-context?project_id=south").status_code == 409
    plan = qa.client.get(URL + "plan-context?project_id=north&include_osm_context=false").json()
    assert plan["include_osm_context"] is False and plan["total_buildings"] == 1
    assert plan["project_id"] == "north" and plan["plots"][0]["name"] == "QA"
    a, b = preview(qa), preview(qa, scene={**options(), "include_osm_context": True})
    assert a["scene"]["data_revision"] == plan["data_revision"]
    assert a["scene"]["source"]["buildings"] == "buildings" and a["bldg_count"] == 1
    assert b["scene"]["source"]["buildings"] == "fused_mvt_buildings" and b["bldg_count"] == 2
    assert a["scene"]["sha256"] != b["scene"]["sha256"]
    assert a["focus_bbox"] == b["focus_bbox"] and not a["draw_selection_outline"]
    c = preview(qa, control_mode="canny", scene=options(boundary=False))
    assert c["scene"]["available"]["water"] and not c["scene"]["supported"]["water"]
    assert not c["scene"]["effective"]["water"] and not c["scene"]["effective"]["boundary"]
    assert not (qa.engine.projects_root / "north" / "layer-settings.duckdb").exists()
    assert qa.db.execute("SELECT count(*) FROM buildings").fetchone() == (1,)


def test_hidden_building_is_preview_only_and_never_charged(qa):
    p = preview(qa, scene=options(buildings=False))
    assert p["bldg_count"] == 0 and p["scene"]["token"] is None
    assert p["scene"]["available"]["buildings"] and not p["scene"]["effective"]["buildings"]
    assert p["scene"]["sha256"] == sha256(Path(p["file_path"]).read_bytes()).hexdigest()
    assert submit(qa, request_for(p)).status_code == 409
    assert submit(qa, {"project_id": "north", "provider": "gemini"}).status_code == 409
    untouched(qa)


@pytest.mark.parametrize("edit", [
    {"preview_token": "unknown"}, {"preview_token": None}, {"scene": None},
    {"view_preset": "birdseye_sw"}, {"base_plot_id": "2"}, {"target_plot_name": "OTHER"},
    {"base_scope": "all"}, {"width": 512}, {"height": 512}, {"draw_selection_outline": True},
    {"control_mode": "plan_white"}, {"project_id": "south"}, {"scene": options(roads=False)},
    {"scene": {**options(), "include_osm_context": True}}, {"generation_mode": "text_only"},
    {"refine_source_path": "not-user-approved.png"}, {"reference_image_paths": ["../other.png"]},
])
def test_mismatch_before_any_side_effect(qa, edit):
    data = request_for(preview(qa))
    assert submit(qa, {**data, **edit}).status_code in (409, 422)
    untouched(qa)


def test_bad_mask_and_stale_layer_revision(qa):
    body = {"project_id": "north", "scope": "all", "control_mode": "white_model"}
    for scene in [options(roads=1), options(plots=True), {**options(), "overrides": {}},
                  {**options(), "path": "bad"}, {**options(), "revision": True}]:
        assert qa.client.post(URL + "depth-preview", json={**body, "scene": scene}).status_code == 422
    p = preview(qa)
    doc = qa.client.get(LAYERS, params={"project_id": "north"}).json()
    doc.pop("sources")
    doc["layers"][0]["color"] = "#ffffcc"
    assert qa.client.post(LAYERS, json=doc).json()["revision"] == 1
    assert submit(qa, request_for(p)).status_code == 409
    assert qa.client.post(URL + "depth-preview", json={**body, "scene": options()}).status_code == 409
    untouched(qa)


@pytest.mark.parametrize("change", ["geometry", "data", "registry", "png", "version", "session", "timeout", "restart"])
def test_stale_server_snapshot_rejected(qa, change, monkeypatch):
    from desktop.backend import stage15_scene as service
    p = preview(qa)
    if change == "geometry":
        qa.db.execute("UPDATE buildings SET height_m = 35")
    elif change == "data":
        qa.engine._project_versions["north"] = 5
    elif change == "registry":
        reg = qa.engine._ensure_registry()
        reg["active_project_id"] = "south"
        qa.engine._write_registry(reg)  # middleware still has the original binding
    elif change == "png":
        Path(p["file_path"]).write_bytes(b"replaced")
    elif change == "version":
        monkeypatch.setattr(service, "APP_VERSION", "different-build")
    elif change == "session":
        rotated = token_hex(16)
        monkeypatch.setenv("UD_SESSION_TOKEN", rotated)
        qa.client.headers.update({"X-UD-Token": rotated})
    elif change == "timeout":
        monkeypatch.setattr(service, "monotonic", lambda: float("inf"))
    else:
        service._tickets.clear()
    result = submit(qa, request_for(p))
    assert result.status_code == 409 and p["scene"]["token"] not in result.text
    untouched(qa)


def test_exact_png_and_extra_upload_single_use_after_concurrent_submit(qa, tmp_path):
    p = preview(qa, scene=options(water=False, roads=False))
    expected = Path(p["file_path"]).read_bytes()
    assert sha256(expected).hexdigest() == p["scene"]["sha256"] and p["scene"]["token"]
    image = BytesIO()
    Image.new("RGB", (20, 20), "red").save(image, "PNG")
    upload = qa.client.post(URL + "upload-reference", json={
        "project_id": "north", "filename": "extra.png", "data_base64": b64encode(image.getvalue()).decode(),
    }).json()
    extra = Path(upload["file_path"])
    original_extra = extra.read_bytes()
    data = {**request_for(p), "base_image_path": str(tmp_path / "not-an-approved-base.png"),
            "reference_image_paths": [str(extra)]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: submit(qa, data), range(2)))
    assert sorted(r.status_code for r in replies) == [200, 409]
    qa.jobs.submit_job.assert_called_once()
    extra.write_bytes(b"changed after submission")
    outcome = qa.jobs.submit_job.call_args.kwargs["fn"](Mock())
    qa.provider.return_value.generate.assert_called_once()
    call = qa.provider.return_value.generate.call_args.kwargs
    assert call["reference_image"] == expected and call["reference_images"] == [original_extra]
    assert Path(outcome["output_path"]).is_file()
    sidecar = Path(outcome["output_path"]).with_suffix(".json").read_text(encoding="utf-8")
    assert p["scene"]["token"] not in sidecar and qa.client.headers["X-UD-Token"] not in sidecar
    assert submit(qa, data).status_code == 409


def test_queue_race_and_explicit_bbox(qa):
    box = [0.001, 0.001, 0.004, 0.004]
    p = preview(qa, scope="bbox", bbox=box, plot_id=None, target_plot_name=None)
    data = {**request_for(p), "base_bbox": box}
    assert submit(qa, {**data, "base_bbox": [0.001, 0.001, 0.00400001, 0.004]}).status_code == 409
    p = preview(qa, scope="bbox", bbox=box, plot_id=None, target_plot_name=None)
    assert submit(qa, {**request_for(p), "base_bbox": box}).status_code == 200
    qa.db.execute("UPDATE buildings SET height_m = 19")
    with pytest.raises(Exception, match="重新预览"):
        qa.jobs.submit_job.call_args.kwargs["fn"](Mock())
    qa.provider.assert_not_called()


def test_sd_receives_the_approved_pixels(qa, monkeypatch):
    from src.engines import stable_diffusion_engine as sd
    mock = Mock()
    mock.return_value.run.return_value = SimpleNamespace(images=[Image.new("RGB", (8, 8))], seed=1)
    monkeypatch.setattr(sd, "SDPipeline", mock)
    qa.sd.return_value = {"online": True, "url": "http://127.0.0.1:1"}
    p = preview(qa, control_mode="plan_white")
    qa.ready.return_value = False
    assert submit(qa, {**request_for(p), "provider": "auto"}).status_code == 200
    qa.ready.return_value = True  # A later cloud login must not switch a queued request to paid generation.
    qa.sd.return_value = {"online": False}
    qa.jobs.submit_job.call_args.kwargs["fn"](Mock())
    with Image.open(p["file_path"]) as expected:
        assert mock.return_value.add_controlnet.call_args.args[0].tobytes() == expected.convert("RGB").tobytes()
    mock.return_value.run.assert_called_once()
    qa.sd.assert_called_once()
    qa.provider.assert_not_called()


def test_blank_or_ambiguous_id_cannot_fall_back_to_another_selection(qa):
    data = {"project_id": "north", "control_mode": "white_model", "scope": "plot", "plot_id": "1",
            "target_plot_name": "QA", "scene": options()}
    for edit in [{"plot_id": ""}, {"plot_id": "  "}, {"target_plot_id": 2},
                 {"plot_name": "other"}, {"mode": "plan_white"}]:
        assert qa.client.post(URL + "depth-preview", json={**data, **edit}).status_code == 422
    untouched(qa)


def test_numeric_zero_without_a_name_is_a_valid_plot(qa):
    qa.db.execute("UPDATE plots SET plot_id=0")
    p = preview(qa, plot_id=0, target_plot_name=None)
    assert p["plot_id"] == "0"
    assert submit(qa, {**request_for(p), "base_plot_id": 0, "target_plot_name": None}).status_code == 200
    qa.jobs.submit_job.assert_called_once()


def test_photo_and_text_paths_without_scene_remain_independent(qa):
    image = BytesIO()
    Image.new("RGB", (16, 16), "blue").save(image, "PNG")
    upload = qa.client.post(URL + "upload-reference", json={
        "project_id": "north", "filename": "reference.png", "data_base64": b64encode(image.getvalue()).decode(),
    }).json()
    for mode in ("photo_guided", "text_only"):
        payload = {"project_id": "north", "provider": "gemini", "generation_mode": mode, "prompt": "QA"}
        if mode == "photo_guided":
            payload["base_image_path"] = upload["file_path"]
        assert submit(qa, payload).status_code == 200
        qa.jobs.submit_job.call_args.kwargs["fn"](Mock())
        ref = qa.provider.return_value.generate.call_args.kwargs["reference_image"]
        assert ref == (Path(upload["file_path"]) if mode == "photo_guided" else None)


# The comparison router checks the actual backing database, not a stand-in object.
# Preserve the existing in-memory fixture for every non-handoff test.
def _lock_parcel(qa, parcel="1", title="QA", updated_at=1.0):
    import json
    db = qa.db
    db.execute("CREATE TABLE IF NOT EXISTS stage_bus(stage_code VARCHAR, key VARCHAR, "
               "payload_json VARCHAR, updated_at DOUBLE, PRIMARY KEY(stage_code,key))")
    db.execute("INSERT OR REPLACE INTO stage_bus VALUES ('04','target_plot',?,?)",
               [json.dumps({"plot_id": parcel, "name": title}), updated_at])


def _local_reference(qa, project="north", name="QA.png", color="blue"):
    data = BytesIO()
    Image.new("RGB", (40, 36), color).save(data, "PNG")
    return qa.client.post(URL + "upload-reference", json={
        "project_id": project, "filename": name, "data_base64": b64encode(data.getvalue()).decode(),
    })


def _send_photo(qa, item):
    return submit(qa, {"project_id": "north", "generation_mode": "photo_guided",
                       "base_scope": "plot", "base_plot_id": "1", "target_plot_name": "QA",
                       "comparison_plot_id": "1", "provider": "gemini", "prompt": "QA fixture",
                       "reference_image_paths": [item["file_path"]], "base_image_path": item["file_path"]})


def _run_and_reopen(qa):
    import json
    outcome = qa.jobs.submit_job.call_args.kwargs["fn"](Mock())
    path = Path(outcome["output_path"])
    assert path.is_file()
    with Image.open(path) as generated:
        generated.verify()
    page = qa.client.get(URL + "config").json()
    assert page["project_id"] == "north"
    item = next(e for e in page["gallery"] if e["image_url"] == outcome["image_url"])
    origin = item["comparison_origin"]
    assert origin == outcome["comparison_origin"]
    assert origin["project_id"] == "north" and origin["plot_id"] == origin["base_plot_id"] == "1"
    sidecar = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))["comparison_origin"]
    assert all(x not in str(sidecar) for x in ("prompt", "token", "file_path", "output_path", str(path.parent)))
    assert sidecar["after_sha256"] == sha256(path.read_bytes()).hexdigest()
    return item


def _send_pair(qa, item, original=None, **fields):
    body = {"project_id": "north", "plot_id": "1", "plot_name": "QA",
            "stage15_item_id": item["filename"], "after_url": item["image_url"]}
    if original:
        body["before_url"] = original["image_url"]
    return qa.client.post("/api/v1/aigc/stage10/before-after", json={**body, **fields})


def test_handoff_photo_history_and_late_reference(qa):
    _lock_parcel(qa)
    ref = _local_reference(qa).json()
    assert ref["project_id"] == "north" and Path(ref["file_path"]).is_file()
    sent = _send_photo(qa, ref)
    assert sent.status_code == 200, sent.text
    item = _run_and_reopen(qa)
    assert item["comparison_origin"]["before_id"] == "uploads/" + ref["filename"]
    original = Path(ref["file_path"])
    used = qa.provider.return_value.generate.call_args.kwargs["reference_image"]
    assert (used if isinstance(used, bytes) else Path(used).read_bytes()) == original.read_bytes()
    ok = _send_pair(qa, item, ref)
    assert ok.status_code == 200 and ok.json()["before_image_url"] == ref["image_url"]
    different = _local_reference(qa, color="green").json()
    assert _send_pair(qa, item, different).status_code == 409
    assert _send_pair(qa, item).status_code == 409
    original.write_bytes(Path(different["file_path"]).read_bytes())
    assert _send_pair(qa, item, ref).status_code == 409
    _lock_parcel(qa, "2", "Second")
    assert _send_pair(qa, item, ref).status_code == 409
    qa.db.execute("DELETE FROM stage_bus WHERE stage_code='04'")
    assert _send_pair(qa, item, ref).status_code == 409
    assert qa.provider.return_value.generate.call_count == 1


def test_handoff_verified_white_png_and_legacy_history(qa):
    _lock_parcel(qa)
    p = preview(qa, scene=options(water=False))
    sent = submit(qa, {**request_for(p), "comparison_plot_id": "1"})
    assert sent.status_code == 200, sent.text
    item = _run_and_reopen(qa)
    assert item["comparison_origin"]["before_id"] is None
    assert qa.provider.return_value.generate.call_args.kwargs["reference_image"] == Path(p["file_path"]).read_bytes()
    ok = _send_pair(qa, item)
    assert ok.status_code == 200, ok.text
    assert ok.json()["before_image_url"] is None and ok.json()["after_image_url"] == item["image_url"]
    path = Path(item["output_path"])
    original = path.read_bytes()
    path.write_bytes(b"invalidated")
    assert _send_pair(qa, item).status_code == 409
    path.write_bytes(original)
    path.with_suffix(".json").write_text("{}")
    gallery = qa.client.get(URL + "config").json()["gallery"]
    assert gallery[0]["image_url"] == item["image_url"] and gallery[0]["comparison_origin"] is None
    assert _send_pair(qa, item).status_code == 409
    assert _send_pair(qa, item, stage15_item_id=None).status_code == 200


def test_handoff_reject_wrong_project_and_race_before_provider(qa, tmp_path):
    _lock_parcel(qa)
    assert _local_reference(qa, project="south").status_code == 409
    assert qa.client.post(URL + "upload-reference", json={"filename": "old.png", "data_base64": "AA"}).status_code == 422
    ref = _local_reference(qa).json()
    assert _send_photo(qa, ref).status_code == 200
    _lock_parcel(qa, "2", "Second")
    with pytest.raises(Exception, match="锁定|变化"):
        qa.jobs.submit_job.call_args.kwargs["fn"](Mock())
    qa.provider.assert_not_called()
    reg = qa.engine._ensure_registry()
    reg["active_project_id"] = "south"
    qa.engine._write_registry(reg)
    assert _local_reference(qa).status_code == 409
    assert len(list((tmp_path / "output/aigc/north/uploads").glob("*.png"))) == 1
    assert not (tmp_path / "output/aigc/south").exists()

def test_handoff_preserves_existing_pair_without_matching_before(qa):
    _lock_parcel(qa)
    first = _local_reference(qa, color="coral").json()
    assert _send_photo(qa, first).status_code == 200
    pair = _send_pair(qa, _run_and_reopen(qa), first)
    assert pair.status_code == 200
    assert submit(qa, {**request_for(preview(qa)), "comparison_plot_id": "1"}).status_code == 200
    white = _run_and_reopen(qa)
    assert white["comparison_origin"]["before_id"] is None
    blocked = _send_pair(qa, white)
    assert blocked.status_code == 409 and "已保留原对比" in blocked.json()["detail"]
    active = qa.client.get("/api/v1/aigc/stage10/before-after",
                           params={"project_id": "north", "plot_id": "1", "plot_name": "QA"})
    assert active.json() == pair.json()
    manual = _send_pair(qa, white, stage15_item_id=None)
    assert manual.status_code == 200
    assert manual.json()["before_url"] == first["image_url"]
    assert manual.json()["after_url"] == white["image_url"]
