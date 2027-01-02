from time import monotonic, sleep
from threading import Event

import geopandas as gpd
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pyproj import Geod
from shapely.geometry import Polygon

from desktop.backend.job_manager import JobManager
from desktop.backend.main import create_app
from desktop.backend.routers import delivery_skills
from src.core.runtime_adapter import set_active_project_id
from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID, SpatialEngineV2
from src.engines.osm_fetcher import OSMDataFetcher


@pytest.fixture
def project(tmp_path, monkeypatch):
    set_active_project_id(DEFAULT_PROJECT_ID)
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path / "user-data"))
    engine = SpatialEngineV2(projects_root=tmp_path / "projects")
    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: engine)
    engine.create_project("nanjing", "南京测试", "南京", clone_default=False, bbox=[118.78, 32.01, 118.79, 32.02])
    engine.switch_project("nanjing")
    try:
        with TestClient(create_app()) as client:
            yield engine, client
    finally:
        set_active_project_id(DEFAULT_PROJECT_ID)


@pytest.mark.parametrize("code", ["dr_004", "dr_005"])
def test_teaching_boundary_requires_confirmation_for_delivery(project, code):
    from desktop.backend.harness_core.tool_packs.workspace_bootstrap import _handle_confirm_preset_redline
    from desktop.backend.harness_core.tool_registry import ToolContext

    engine, client = project
    assert engine.load_stage_bus_flat()["00_layer_source_boundary"]["origin"] == "preset_seed"
    paths = [("compose-a3", {"code": code}), ("render-drawing", {"drawing_type": code})]
    for endpoint, payload in paths:
        result = client.post(f"/api/v1/delivery/stage13/{endpoint}", json=payload)
        assert result.status_code == 422 and "教学预设" in result.json()["detail"]
    ctx = ToolContext(project_id="nanjing", project_dir=engine.projects_root / "nanjing", engine=engine)
    _handle_confirm_preset_redline(ctx, {})
    for endpoint, payload in paths:
        result = client.post(f"/api/v1/delivery/stage13/{endpoint}", json=payload)
        assert result.status_code == 200, result.text
    source = engine.load_stage_bus_flat()["00_layer_source_boundary"]
    engine.save_stage_bus_item("00", "layer_source_boundary", {**source, "revision": "stale"}, "nanjing")
    assert client.post("/api/v1/delivery/stage13/compose-a3", json={"code": code}).status_code == 409


def test_empty_project_exports_no_demo_layers_or_image(project):
    engine, client = project
    # The teaching project has plots but no buildings.
    dxf = client.post("/api/v1/delivery/stage13/export-dxf", json={"max_buildings": 50})
    assert dxf.status_code == 200, dxf.text
    assert "02_EXISTING_BLDG" in dxf.json()["missing_layers"]
    assert "02_EXISTING_BLDG" not in dxf.json()["active_layers_exported"]

    engine.create_project("blank", "空白工程", clone_default=False)
    engine.switch_project("blank")
    assert "00_layer_source_boundary" not in engine.load_stage_bus_flat()
    assert client.post("/api/v1/delivery/stage13/export-dxf", json={}).status_code == 422

    a3 = client.post("/api/v1/delivery/stage13/compose-a3", json={"code": "dr_004"})
    assert a3.status_code == 422
    drawing = client.post("/api/v1/delivery/stage13/render-drawing", json={"drawing_type": "dr_004"})
    assert drawing.status_code == 422
    guideline = client.post("/api/v1/delivery/stage12/export-docx", json={})
    assert guideline.status_code == 422


def test_failed_word_report_has_no_download(project, tmp_path, monkeypatch):
    _, client = project
    manager = JobManager()
    monkeypatch.setattr(delivery_skills, "get_job_manager", lambda: manager)

    def fail(**kwargs):
        raise ValueError("编译失败")

    monkeypatch.setattr(delivery_skills, "run_full_pipeline", fail)
    response = client.post("/api/v1/delivery/stage13/compile-report", json={"mode": "full"})
    assert response.status_code == 200
    data = response.json()
    until = monotonic() + 5
    while monotonic() < until:
        if manager.get_job(data["job_id"])["status"] == "failed":
            break
        sleep(0.02)
    assert manager.get_job(data["job_id"])["status"] == "failed"
    assert not data.get("download_url")
    assert not list(tmp_path.rglob("*.docx"))


def test_osm_failure_cannot_save_synthetic_features(tmp_path, monkeypatch):
    engine = OSMDataFetcher()
    monkeypatch.setattr(engine, "_query_overpass", lambda query: None)
    with pytest.raises(RuntimeError, match="Overpass"):
        engine.fetch_by_bbox(32.01, 118.78, 32.02, 118.79, output_dir=str(tmp_path))
    assert not list(tmp_path.iterdir())


def test_boundary_import_transforms_and_preserves_existing_data(project, tmp_path):
    engine, client = project
    shape = Polygon([(118.782, 32.012), (118.786, 32.012), (118.786, 32.016), (118.782, 32.016)])
    boundary = tmp_path / "boundary.shp"
    gpd.GeoDataFrame({"name": ["红线"]}, geometry=[shape], crs=4326).to_crs(32650).to_file(boundary)
    accepted = client.post("/api/v1/assets/ingest/local", json={"file_path": str(boundary), "layer_type": "boundary"})
    assert accepted.status_code == 200, accepted.text
    original = engine.get_layer_geojson("boundary")
    assert original["features"][0]["geometry"]["coordinates"][0][0] == pytest.approx([118.782, 32.012])
    area, _ = Geod(ellps="WGS84").geometry_area_perimeter(shape)
    sandbox = client.get("/api/v1/strategy/stage08/landuse-sandbox").json()
    assert sandbox["gfa_balance"]["total_site_area_m2"] == pytest.approx(abs(area), rel=0.002)
    dashboard = client.get("/api/v1/diagnosis/datav/payload").json()
    assert dashboard["boundary_ha"] == pytest.approx(abs(area) / 10000, abs=0.06)
    a3 = client.post("/api/v1/delivery/stage13/compose-a3", json={"code": "dr_004"})
    assert a3.status_code == 200, a3.text
    assert "/nanjing/" in a3.json()["a3_url"]
    assert client.get(a3.json()["a3_url"]).headers["content-type"] == "image/png"
    broken = tmp_path / "broken.geojson"
    broken.write_text("broken", encoding="utf-8")
    failed = client.post("/api/v1/assets/ingest/local", json={"file_path": str(broken), "layer_type": "boundary"})
    assert failed.status_code == 422
    assert engine.get_layer_geojson("boundary") == original

    replacement = tmp_path / "replacement.geojson"
    gpd.GeoDataFrame({"name": ["另一条红线"]}, geometry=[shape.buffer(0.001)], crs=4326).to_file(replacement)
    with pytest.raises(ValueError, match="roads"):
        engine.ingest_local_layers({"boundary": replacement, "roads": broken}, "nanjing")
    assert engine.get_layer_geojson("boundary") == original


def test_target_plot_persists_and_missing_data_is_reported(project):
    engine, client = project
    locked = client.post("/api/v1/diagnosis/target-plot", json={"project_id": "nanjing", "plot_id": 1})
    assert locked.status_code == 200
    target = locked.json()["target_plot"]
    assert "buildings" in target["missing_layers"]
    assert target["metrics"]["bldg_count"] is None
    engine.create_project("chengdu", "成都测试", "成都", clone_default=False)
    engine.switch_project("chengdu")
    assert client.get("/api/v1/diagnosis/target-plot").json()["target_plot"] is None
    engine.switch_project("nanjing")
    assert client.get("/api/v1/diagnosis/target-plot").json()["target_plot"] == target
    reopened = SpatialEngineV2(projects_root=engine.projects_root)
    assert reopened.load_stage_bus_flat("nanjing")["04_target_plot"] == target


def test_catalog_quality_and_streetview_use_current_project(project):
    _, client = project
    catalog = client.get("/api/v1/assets/catalog").json()
    assert not next(c for c in catalog["categories"] if c["id"] == "buildings")["exists"]
    quality = client.get("/api/v1/assets/quality-check").json()
    assert next(c for c in quality["items"] if c["id"] == "buildings")["record_count"] == 0
    assert client.get("/api/v1/assets/streetview/points").json()["count"] == 0


def test_custom_documents_are_only_loaded_for_their_project(project):
    from src.engines.rag_engine import add_custom_document, load_custom_rag_knowledge

    engine, _ = project
    name = "独立项目专属任务书.txt"
    assert add_custom_document(name, "老门东试验项目须独立保留这一组风貌样本。") > 0
    assert name in {row["source"] for row in load_custom_rag_knowledge().values()}
    engine.create_project("chengdu", "成都测试", "成都", clone_default=False)
    engine.switch_project("chengdu")
    assert name not in {row["source"] for row in load_custom_rag_knowledge().values()}


def test_project_report_publishes_only_saved_project_content(project):
    engine, client = project
    text = "南京工程已保存的总体构思。"
    engine.save_stage_bus_item("06", "design_concept", text, "nanjing")
    response = client.post("/api/v1/delivery/stage13/compile-report", json={"mode": "light"})
    assert "download_url" not in response.json()
    job_id = response.json()["job_id"]
    until = monotonic() + 5
    while monotonic() < until:
        job = delivery_skills.get_job_manager().get_job(job_id)
        if job["status"] in ("failed", "succeeded", "cancelled"):
            break
        sleep(0.02)
    assert job["status"] == "succeeded", job["error"]
    assert "/nanjing/" in job["result"]["download_url"]
    doc = Document(job["result"]["output_path"])
    contents = "\n".join(p.text for p in doc.paragraphs)
    assert text in contents
    assert "尚未纳入" in contents
    assert "伪满皇宫" not in contents


def test_job_cannot_be_cancelled_after_beginning_publication():
    manager = JobManager()
    publishing = Event()
    complete = Event()

    def worker(ctx):
        ctx.begin_commit()
        publishing.set()
        assert complete.wait(5)
        return {"published": True}

    job_id = manager.submit_job("交付", "report_compile", worker)["job_id"]
    try:
        assert publishing.wait(2)
        assert not manager.cancel_job(job_id)
    finally:
        complete.set()
    until = monotonic() + 5
    while monotonic() < until:
        job = manager.get_job(job_id)
        if job["status"] != "running":
            break
        sleep(0.02)
    assert job["status"] == "succeeded"
