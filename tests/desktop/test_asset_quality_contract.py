"""Exercise the desktop audit routes without touching an installed project."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop.backend.routers import site_assets
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project


@pytest.fixture
def sample(monkeypatch, tmp_path):
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    engine.create_project("audit", "质量测试", "测试", clone_default=False)
    app = FastAPI()
    app.include_router(site_assets.router)
    with bind_project("audit"), TestClient(app) as client:
        yield engine, client
    for conn in engine._connections.values():
        conn.close()


def test_counts_are_current_and_additional_layers_do_not_inflate_catalog(sample, tmp_path):
    engine, client = sample
    for layer, count in {"boundary": 1, "plots": 2, "buildings": 48, "roads": 6, "landuse": 2}.items():
        features = []
        for i in range(count):
            x, y = 104 + (i % 8) * 0.001, 30 + (i // 8) * 0.001
            ring = [[x, y], [x+.0005, y], [x+.0005, y+.0005], [x, y+.0005], [x, y]]
            geom = {"type": "Polygon", "coordinates": [ring]}
            if layer == "roads":
                geom = {"type": "LineString", "coordinates": ring[:2]}
            features.append({"type": "Feature", "properties": {"name": str(i)}, "geometry": geom})
        path = tmp_path / f"{layer}.geojson"
        path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf8")
        res = client.post("/api/v1/assets/ingest/local", json={
            "project_id": "audit", "layer_type": layer, "file_path": str(path),
        })
        assert res.status_code == 200, res.text
        assert res.json()["result"]["feature_count"] == count
    cat = client.get("/api/v1/assets/catalog").json()
    assert len(cat["categories"]) == 16 and cat["readiness"]["loaded"] == 3
    result = client.post("/api/v1/assets/quality-check", json={"project_id": "audit"}).json()
    assert result["project_id"] == "audit" and len(result["items"]) == 16
    for payload, key in ((cat, "categories"), (result, "items")):
        rows = {r["id"]: r for r in payload[key] + payload["additional_layers"]}
        assert [rows[k]["record_count"] for k in ("boundary", "key_plots", "buildings", "roads", "landuse")] == [1, 2, 48, 6, 2]
    assert rows["key_plots"]["source_kind"] == rows["roads"]["source_kind"] == "imported"
    assert rows["poi"]["source_kind"] == "unknown"
    assert rows["buildings"]["quality_scope"] == "geometry"
    assert rows["roads"]["valid_geom_ratio"] == 1 and rows["landuse"]["check_status"] == "pass"
    assert rows["poi"]["record_count"] == 0 and rows["poi"]["valid_geom_ratio"] is None
    assert result["overall_status"] != "PASS"
    engine._get_connection("audit").execute("UPDATE buildings SET geom = NULL")
    result = client.get("/api/v1/assets/quality-check").json()
    row = next(it for it in result["items"] if it["id"] == "buildings")
    assert row["valid_geom_ratio"] == 0 and row["check_status"] == "error"
    assert result["overall_status"] == "FAIL"


def test_empty_and_stale_projects_do_not_pass(sample):
    _, client = sample
    assert client.post("/api/v1/assets/quality-check", json={"project_id": "old"}).status_code == 409
    result = client.get("/api/v1/assets/quality-check").json()
    assert result["overall_status"] != "PASS"
    assert not any(r["check_status"] == "pass" for r in result["items"])
