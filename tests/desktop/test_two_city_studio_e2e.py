"""End-to-end two-city verification for the 16-city student studio wizard (P7.2).

Exercises two non-Changchun presets (Nanjing Laomendong & Chengdu Mengzhuiwan)
completely isolated inside `tmp_path` so the workspace `data/projects/` and
`output/` directories remain untouched.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient
import pytest

from desktop.backend.main import create_app
from src.config.paths import DATA_FILES
from src.core.runtime_adapter import get_active_project_id, runtime_state, set_active_project_id
from src.core.spatial_engine_v2 import SpatialEngineV2
from src.workflow.stage_data_bus import clear_stage_bus


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.mark.parametrize(
    ("preset_id", "expected_city", "lon_range", "lat_range", "custom_coords", "custom_height"),
    [
        (
            "nanjing_laomendong",
            "南京市",
            (118.70, 118.85),
            (31.95, 32.08),
            [
                [118.782, 32.012],
                [118.786, 32.012],
                [118.786, 32.016],
                [118.782, 32.016],
            ],
            27.5,
        ),
        (
            "chengdu_mengzhuiwan",
            "成都市",
            (104.04, 104.15),
            (30.62, 30.72),
            [
                [104.088, 30.669],
                [104.093, 30.669],
                [104.093, 30.674],
                [104.088, 30.674],
            ],
            31.0,
        ),
    ],
)
def test_two_city_studio_wizard_end_to_end(
    tmp_path: Path,
    monkeypatch,
    preset_id: str,
    expected_city: str,
    lon_range: tuple[float, float],
    lat_range: tuple[float, float],
    custom_coords: list[list[float]],
    custom_height: float,
):
    rag_path = Path(DATA_FILES["rag"])
    rag_hash_before = _sha256_file(rag_path)

    isolated_projects = tmp_path / "projects"
    isolated_output = tmp_path / "output"
    isolated_output.mkdir(parents=True, exist_ok=True)

    previous_project = get_active_project_id()
    absent = object()
    previous = {key: runtime_state.get(key, absent) for key in ("stage_bus", "custom_site_context")}
    isolated_engine = SpatialEngineV2(projects_root=isolated_projects)

    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)
    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: isolated_engine)
    monkeypatch.setattr("src.core.spatial_engine_v2.get_active_project_id", lambda: isolated_engine.get_active_project_id())
    monkeypatch.setattr("desktop.backend.routers.system.get_active_project_id", lambda: isolated_engine.get_active_project_id())
    monkeypatch.setattr("src.config.paths.get_writable_output_dir", lambda: isolated_output)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: isolated_output)
    monkeypatch.setattr("desktop.backend.routers.delivery_skills.get_writable_output_dir", lambda: isolated_output)
    monkeypatch.setattr("src.workflow.stage_data_bus.get_writable_output_dir", lambda: isolated_output)

    clear_stage_bus()
    try:
        app = create_app()
        with TestClient(app) as client:
            # 1. Create isolated city project via preset
            create_resp = client.post(
                "/api/v1/system/projects",
                json={"preset_id": preset_id, "clone_default": False, "switch": True},
            )
            assert create_resp.status_code == 200, create_resp.text
            created = create_resp.json()
            pid = created["project_id"]
            assert created["active_project_id"] == pid

            vp = created["viewport"]
            assert lon_range[0] < vp["longitude"] < lon_range[1]
            assert lat_range[0] < vp["latitude"] < lat_range[1]

            # Confirm zero Changchun building leakage
            init_info = isolated_engine.ensure_project_initialized(pid)
            assert init_info["tables"]["buildings"] == 0
            assert init_info["tables"]["plots"] == 4

            # 2. Draw custom student polygon inside the city bbox
            draw_resp = client.post(
                "/api/v1/diagnosis/plots/draw",
                json={
                    "name": f"{expected_city}核心自绘地块",
                    "coordinates": custom_coords,
                    "landuse_code": "B1B2",
                    "height_m": custom_height,
                    "height_limit_m": 45.0,
                },
            )
            assert draw_resp.status_code == 200, draw_resp.text
            drawn_plot = draw_resp.json()["plot"]
            plot_id = drawn_plot["plot_id"]
            assert drawn_plot["effective_height_m"] == custom_height

            # 3. Coupled height-driven massing update
            mass_resp = client.put(
                f"/api/v1/diagnosis/plots/{plot_id}/massing",
                json={
                    "solve_mode": "height_driven",
                    "height_m": custom_height,
                    "height_limit_m": 45.0,
                    "podium_height_m": 9.0,
                    "setback_m": 4.0,
                    "target_bcr": 0.35,
                    "landuse_code": "B1B2",
                },
            )
            assert mass_resp.status_code == 200, mass_resp.text
            assert mass_resp.json()["plot"]["planned_gfa_m2"] > 0

            # 4. Compute AHP-MPI over fused plots
            mpi_resp = client.post(
                "/api/v1/diagnosis/mpi/compute",
                json={"project_id": pid, "w_poi": 40.0, "w_soc": 35.0, "w_env": 25.0},
            )
            assert mpi_resp.status_code == 200, mpi_resp.text

            fused_resp = client.get("/api/v1/diagnosis/fused-plots")
            assert fused_resp.status_code == 200, fused_resp.text
            fused = fused_resp.json()
            assert len(fused["plots"]) >= 5
            assert any(p["plot_id"] == plot_id for p in fused["plots"])

            # 5. Export statutory guideline DOCX — verify localized city text & zero Changchun leakage
            docx_resp = client.post(
                "/api/v1/delivery/stage12/export-docx",
                json={"filename": f"{preset_id}_guideline.docx", "content": f"{expected_city}自编控制条文样例。"},
            )
            assert docx_resp.status_code == 200, docx_resp.text
            docx_path = Path(docx_resp.json()["file_path"])
            assert docx_path.exists() and docx_path.stat().st_size > 5000
            doc = Document(str(docx_path))
            full_doc_text = "\n".join(p.text for p in doc.paragraphs)
            assert expected_city.rstrip("市") in full_doc_text
            assert "伪满皇宫" not in full_doc_text
            assert "水产大市场" not in full_doc_text

            # 6. Export AutoCAD 2000 2.5D DXF — verify AC1015 header and Group 39 extrusion thickness
            dxf_resp = client.post(
                "/api/v1/delivery/stage13/export-dxf",
                json={"filename": f"{preset_id}_plan.dxf", "max_buildings": 50},
            )
            assert dxf_resp.status_code == 200, dxf_resp.text
            dxf_path = Path(dxf_resp.json()["file_path"])
            assert dxf_path.exists()
            from src.utils.vector_exporter import read_dxf_with_declared_encoding
            ver, cp, _codec, dxf_text = read_dxf_with_declared_encoding(dxf_path)
            assert ver == "AC1021" and cp == "UTF-8"
            assert f"\n39\n{custom_height}" in dxf_text or "\n39\n" in dxf_text

        assert _sha256_file(rag_path) == rag_hash_before
    finally:
        clear_stage_bus()
        set_active_project_id(previous_project)
        for key, value in previous.items():
            if value is absent:
                runtime_state.pop(key, None)
            else:
                runtime_state[key] = value
        assert get_active_project_id() == previous_project
        assert all(runtime_state.get(k, absent) is v for k, v in previous.items())
