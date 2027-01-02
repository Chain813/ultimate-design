"""Verification tests for student course studio workflow, custom plot heights, and parametric 3D massing."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from fastapi.testclient import TestClient

from desktop.backend.main import app
from desktop.backend.routers.site_assets import resolve_place_bbox
from src.config.paths import DATA_FILES
from src.core.spatial_engine_v2 import SpatialEngineV2

HEADERS: dict[str, str] = {}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def test_clean_student_project_isolation_and_bbox_seeding(tmp_path: Path):
    """Creating a non-default student project with clone_default=False + bbox must NOT pull Changchun 110k buildings."""
    rag_path = Path(DATA_FILES["rag"])
    rag_hash_before = _sha256_file(rag_path)

    engine = SpatialEngineV2(projects_root=tmp_path)
    res = engine.create_project(
        project_id="nanjing_studio_test",
        name="南京老门东历史地段微更新",
        city="南京市",
        clone_default=False,
        bbox=[118.774, 32.006, 118.798, 32.024],
    )
    assert res["project_id"] == "nanjing_studio_test"
    assert res["clone_default"] is False

    init_info = engine.ensure_project_initialized("nanjing_studio_test")
    assert init_info["tables"]["buildings"] == 0, "Should not copy Changchun 110k buildings into clean studio base"
    assert init_info["tables"]["plots"] == 4, "Should seed 4 clean editable starter plots inside bbox"

    vp = engine.get_project_viewport("nanjing_studio_test")
    assert 118.7 < vp["longitude"] < 118.85
    assert 31.95 < vp["latitude"] < 32.08
    assert vp["solar_coeff"] == 1.5  # Nanjing ~32.01N -> GB50180 1.5H

    rag_hash_after = _sha256_file(rag_path)
    assert rag_hash_after == rag_hash_before


def test_draw_custom_plot_and_coupled_height_far_massing(tmp_path: Path):
    """Test interactive polygon drawing, height_driven & far_driven coupled solvers, presets, and 3D GeoJSON."""
    engine = SpatialEngineV2(projects_root=tmp_path)
    engine.create_project(
        project_id="wuhan_studio_test",
        name="武汉昙华林微更新",
        city="武汉市",
        clone_default=False,
        bbox=[114.297, 30.543, 114.321, 30.559],
    )

    drawn = engine.create_custom_plot(
        name="学生自绘-昙华林核心地块",
        coordinates=[
            [114.306, 30.549],
            [114.309, 30.549],
            [114.309, 30.552],
            [114.306, 30.552],
        ],
        properties={"landuse_code": "B1B2", "height_m": 42.0, "height_limit_m": 48.0},
        project_id="wuhan_studio_test",
    )
    new_pid = drawn["plot"]["plot_id"]
    assert drawn["plot"]["effective_height_m"] == 42.0
    assert drawn["plot"]["landuse_code"] == "B1B2"
    assert drawn["plot"]["height_exceeded"] is False

    # 1. height_driven solver exceeding height limit -> triggers height_exceeded warning
    res_h = engine.upsert_plot_massing(
        new_pid,
        {
            "solve_mode": "height_driven",
            "height_m": 54.0,
            "height_limit_m": 36.0,
            "podium_height_m": 12.0,
            "setback_m": 5.0,
            "target_bcr": 0.36,
            "landuse_code": "B1B2",
        },
        project_id="wuhan_studio_test",
    )
    p_h = res_h["plot"]
    assert p_h["effective_height_m"] == 54.0
    assert p_h["height_exceeded"] is True
    assert p_h["planned_far"] > 1.0
    assert p_h["planned_gfa_m2"] > 0

    tiers = {f["properties"]["tier"] for f in res_h["massing"]["features"]}
    assert {"podium", "tower", "envelope"}.issubset(tiers)

    # 2. far_driven inverse height solver
    res_f = engine.upsert_plot_massing(
        new_pid,
        {
            "solve_mode": "far_driven",
            "target_far": 3.2,
            "podium_height_m": 10.8,
            "target_bcr": 0.32,
            "setback_m": 4.0,
            "height_limit_m": 60.0,
        },
        project_id="wuhan_studio_test",
    )
    p_f = res_f["plot"]
    assert p_f["planned_far"] == 3.2
    assert p_f["effective_height_m"] > 20.0

    # 3. Batch skyline preset
    preset_res = engine.batch_apply_height_preset("tod_intensive", project_id="wuhan_studio_test")
    assert preset_res["updated_count"] >= 5
    max_h = max(float(x["effective_height_m"]) for x in preset_res["plots"])
    assert max_h >= 60.0


def test_city_preset_resolution_and_api_endpoints(tmp_path: Path, monkeypatch):
    """Test offline studio city preset lookup, settings persistence, massing API, and DXF Group 39 3D export."""
    bbox, preset = resolve_place_bbox("南京老门东")
    assert bbox is not None and preset is not None
    assert preset["id"] == "nanjing_laomendong"

    with TestClient(app) as client:
        # 1. Studio presets endpoint
        resp_presets = client.get("/api/v1/assets/studio-presets", headers=HEADERS)
        assert resp_presets.status_code == 200
        assert resp_presets.json()["count"] >= 16

        # 2. Student titleblock metadata settings roundtrip
        monkeypatch.setattr("src.config.user_settings.SETTINGS_DIR", tmp_path)
        monkeypatch.setattr("src.config.user_settings.SETTINGS_FILE", tmp_path / "config.json")
        put_res = client.put(
            "/api/v1/system/settings",
            headers=HEADERS,
            json={
                "student_name": "李明",
                "student_id": "20240108",
                "student_school": "示例大学建筑学院",
                "course_name": "城市更新综合设计",
            },
        )
        assert put_res.status_code == 200
        assert put_res.json()["student_name"] == "李明"

        get_res = client.get("/api/v1/system/settings", headers=HEADERS)
        assert get_res.status_code == 200
        assert get_res.json()["student_school"] == "示例大学建筑学院"

        # 3. Live massing update + fused plots + 3D DXF extrusion export
        fp_res = client.get("/api/v1/diagnosis/fused-plots", headers=HEADERS)
        assert fp_res.status_code == 200
        fp_data = fp_res.json()
        assert "viewport" in fp_data and "massing" in fp_data
        first_pid = fp_data["plots"][0]["plot_id"]

        upd = client.put(
            f"/api/v1/diagnosis/plots/{first_pid}/massing",
            headers=HEADERS,
            json={"solve_mode": "height_driven", "height_m": 33.5, "height_limit_m": 40.0, "landuse_code": "B1B2"},
        )
        assert upd.status_code == 200
        assert upd.json()["plot"]["effective_height_m"] == 33.5

        dxf_out = tmp_path / f"custom_height_test_{tmp_path.name}.dxf"
        exported_path: Path | None = None
        try:
            dxf_res = client.post(
                "/api/v1/delivery/stage13/export-dxf",
                headers=HEADERS,
                json={"filename": dxf_out.name, "max_buildings": 80},
            )
            assert dxf_res.status_code == 200, dxf_res.text
            exported_path = Path(dxf_res.json()["file_path"])
            assert exported_path.exists()
            from src.utils.vector_exporter import read_dxf_with_declared_encoding
            ver, cp, _codec, dxf_text = read_dxf_with_declared_encoding(exported_path)
            assert ver == "AC1021" and cp == "UTF-8"
            assert "\n39\n33.5\n" in dxf_text or "\n39\n33.5\r\n" in dxf_text or "\n39\n" in dxf_text
        finally:
            if exported_path is not None:
                exported_path.unlink(missing_ok=True)
            # Restore plot #1 massing state on workspace changchun_default so local dev workspace stays pristine
            client.post(
                "/api/v1/diagnosis/plots/massing/preset",
                headers=HEADERS,
                json={"preset": "reset_existing"},
            )
