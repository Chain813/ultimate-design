"""Project isolation under the desktop entry points, without network or paid generation."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.routers import detail_aigc, nano_banana, system
from src.config import site
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project, get_active_project_id, runtime_state, set_active_project_id
from src.engines.white_model_renderer import WhiteModelRenderer, is_valid_view_preset, resolve_camera_angles
from src.workflow.stage_data_bus import load_stage_output


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    previous = get_active_project_id()
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    app = FastAPI()
    for router in (system.router, detail_aigc.router, nano_banana.router):
        app.include_router(router)
    try:
        with TestClient(app) as client:
            yield engine, client
    finally:
        set_active_project_id(previous)
        for conn in engine._connections.values():
            conn.close()


def test_site_fields_never_cross_projects(monkeypatch):
    with bind_project("isolated_zero"):
        monkeypatch.setitem(runtime_state, "custom_site_context", {
            "city": "测试市", "name": "河口", "bbox": [-0.02, -0.03, 0.02, 0.03],
            "viewport": {"pitch": 0, "bearing": 0, "zoom": 12},
        })
        assert site.get_site_center() == [0.0, 0.0]
        assert site.get_site_fallback_bbox() == [-0.02, -0.03, 0.02, 0.03]
        assert site.get_map_viewport()["pitch"] == site.get_map_viewport()["bearing"] == 0
        assert site.get_default_plot_name() == "河口重点更新地块"
        assert site.get_landmarks() == []
        assert site.get_site_config().get("area_ha") is None
        assert site.get_site_config().get("site_name", "河口") == "河口"
        assert site.get_author_info() == {}
        assert load_stage_output("04", "target_plot") is None


def test_camera_tracks_real_bounds_even_in_demo_city(monkeypatch):
    model = WhiteModelRenderer()
    monkeypatch.setattr(model, "load_data", lambda: None)
    monkeypatch.setattr(model, "_refresh_bounds", lambda: None)
    model.bounds = (125.02, 43.71, 125.04, 43.73)
    camera = model._resolve_camera_view("se")
    assert [camera.target_lng, camera.target_lat] == pytest.approx([125.03, 43.72])
    assert is_valid_view_preset("custom_az-174_p67")
    assert resolve_camera_angles("custom_az-174_p67") == (-174.0, 67.0)
    assert not is_valid_view_preset("custom_az999_p99")


def _switch(engine, client, pid, lon, lat):
    bbox = [lon, lat, lon + 0.02, lat + 0.02]
    response = client.post("/api/v1/system/projects", json={
        "name": f"{pid}片区", "city": f"{pid}市", "project_id": pid, "bbox": bbox, "switch": True,
    })
    assert response.status_code == 200, response.text
    assert response.json()["viewport"]["bbox"] == pytest.approx(bbox)
    assert site.get_site_fallback_bbox() == pytest.approx(bbox)
    assert site.get_site_name() == f"{pid}片区"
    assert not site.get_landmarks()
    assert engine.ensure_project_initialized(pid)["tables"]["buildings"] == 0
    assert load_stage_output("04", "target_plot") is None
    return bbox


def test_blank_site_and_missing_diagnostics(workspace):
    engine, client = workspace
    _switch(engine, client, "nanjing_test", 118.78, 32.01)
    profile = client.get("/api/v1/aigc/stage10/profile").json()
    assert len(profile["candidate_plots"]) == 4
    assert all(p["name"].startswith("nanjing_test") for p in profile["candidate_plots"])
    assert profile["target_plot"].get("mpi") is None
    assert not profile["radar_metrics"]
    assert profile["statutory_redlines"].get("height_limit_m") is None
    for path in ("/api/v1/aigc/stage15/depth-preview", "/api/v1/nano-banana/capture-site-base"):
        assert client.post(path, json={"scope": "all"}).status_code == 422
        assert client.post(path, json={"project_id": "another"}).status_code == 409


def test_current_selection_render_context_and_isolation(workspace):
    engine, client = workspace
    requests = ["/api/v1/aigc/stage15/depth-preview", "/api/v1/nano-banana/capture-site-base"]
    for pid, lon, lat in (("north", 118.78, 32.01), ("south", 104.06, 30.65)):
        bbox = _switch(engine, client, pid, lon, lat)
        conn = engine._get_connection(pid)
        plot = engine.get_white_model_scene(project_id=pid)["plots"][0]
        x0, y0, x1, y1 = plot["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        conn.execute("CREATE TABLE fused_mvt_buildings AS SELECT * FROM buildings WHERE false")
        for table, n, x in (("buildings", 1, cx), ("fused_mvt_buildings", 1, cx),
                            ("fused_mvt_buildings", 2, x1 + 0.0004)):
            conn.execute(f"""INSERT INTO {table}
                (bldg_id, floor, height_m, min_lon, min_lat, max_lon, max_lat, geom)
                SELECT ?, 4, 14, ?, ?, ?, ?, ST_MakeEnvelope(?, ?, ?, ?)""",
                [n] + [x, cy, x + 0.00025, cy + 0.00025] * 2)
        payload = {"project_id": pid, "scope": "plot", "plot_id": plot["plot_id"], "plot_name": plot["name"],
                   "width": 512, "height": 512, "view_preset": "custom_az-41_p54"}
        for path in requests:
            result = client.post(path, json=payload)
            assert result.status_code == 200, result.text
            data = result.json()
            assert data["project_id"] == pid
            assert data["plot_id"] == plot["plot_id"] and data["plot_name"] == plot["name"]
            assert data["view_preset"] == payload["view_preset"]
            assert data["control_mode"] == "white_model"
            assert data["focus_bbox"] == pytest.approx(plot["bbox"])
            assert data["bldg_count"] == 2 and data["focused_bldg_count"] == 1
            output = Path(data.get("file_path") or data["path"])
            with Image.open(output) as image:
                assert image.size == (512, 512)
                assert len(set(image.convert("L").getdata())) > 5
            repeated = client.post(path, json=payload).json()
            assert str(output) != (repeated.get("file_path") or repeated["path"])
            for invalid in ({"plot_id": "9999"}, {"plot_name": "过期地块"}, {"scope": "bbox", "bbox": [0, 0, 0, 0]},
                            {"scope": "bbox", "bbox": [0, 0, 1, 1]}, {"view_preset": "unknown"}):
                assert client.post(path, json={**payload, **invalid}).status_code == 422
        assert engine.get_project_viewport()["bbox"] == pytest.approx(bbox)


def test_render_requires_fresh_gis(workspace, tmp_path, monkeypatch):
    from unittest.mock import Mock

    engine, client = workspace
    pid = "current_project"
    _switch(engine, client, pid, 118.78, 32.01)
    plot = engine.get_white_model_scene(project_id=pid)["plots"][0]
    x0, y0, x1, y1 = plot["bbox"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    stale = tmp_path / "previous-project.png"
    Image.new("RGB", (32, 32), "red").save(stale)
    runner, provider = Mock(), Mock()
    runner.submit_job.return_value = {"job_id": "gis-test"}
    provider.return_value.generate.side_effect = RuntimeError("mock provider reached")
    monkeypatch.setattr(detail_aigc, "get_job_manager", lambda: runner)
    monkeypatch.setattr(detail_aigc, "GeminiImageEngine", provider)
    monkeypatch.setattr(detail_aigc, "is_gemini_image_configured", lambda: True)
    monkeypatch.setattr(detail_aigc, "_check_sd_webui_status", lambda: {"online": False})
    monkeypatch.setattr(detail_aigc, "get_effective_setting", lambda key, default=None: default)
    payload = {
        "project_id": pid, "provider": "gemini",
        "base_scope": "plot", "base_plot_id": plot["plot_id"], "target_plot_name": plot["name"],
        "view_preset": "custom_az-41_p54", "control_mode": "white_model",
        "base_image_path": str(stale), "width": 512, "height": 512,
    }

    def submit():
        response = client.post("/api/v1/aigc/stage15/render", json=payload)
        assert response.status_code == 200, response.text
        return runner.submit_job.call_args.kwargs["fn"]

    with pytest.raises(ValueError, match="建筑"):
        submit()(Mock())
    provider.assert_not_called()
    engine._get_connection(pid).execute("""INSERT INTO buildings
        (bldg_id, floor, height_m, min_lon, min_lat, max_lon, max_lat, geom)
        SELECT 1, 4, 14, ?, ?, ?, ?, ST_MakeEnvelope(?, ?, ?, ?)""", [cx, cy, cx + 0.0003, cy + 0.0003] * 2)
    with pytest.raises(RuntimeError, match="mock provider reached"):
        submit()(Mock())
    provider.return_value.generate.assert_called_once()
    reference = provider.return_value.generate.call_args.kwargs["reference_image"]
    assert Path(reference) != stale
    with Image.open(reference) as white:
        assert white.size == (512, 512)
        white.verify()
