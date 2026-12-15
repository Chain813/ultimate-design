"""Stage 12/13: exercise the real routes and serializers, only temporary projects, no providers."""
from __future__ import annotations

import hashlib
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from shapely.geometry import MultiLineString, Polygon, mapping

from desktop.backend.routers import delivery_skills as routes
from src.core.runtime_adapter import bind_project
from src.utils import vector_exporter

BASE = "/api/v1/delivery/"
PROJECT = {"project_id": "qa-A", "target_plot_id": "0"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path / "userdata"))
    root = tmp_path / "projects"
    for project in ("qa-A", "qa-B"):
        (root / project).mkdir(parents=True)

    def switch(pid):
        (root / "registry.json").write_text(json.dumps({
            "active_project_id": pid,
            "projects": {p: {"project_id": p} for p in ("qa-A", "qa-B")},
        }), encoding="utf8")

    switch("qa-A")

    def fc(geom, name):
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"name": name}, "geometry": mapping(geom)}
        ]}

    data = {
        "boundary": fc(Polygon([(125.35, 43.90), (125.36, 43.90), (125.36, 43.91), (125.35, 43.91)],
                               holes=[[(125.351, 43.901), (125.352, 43.901),
                                       (125.352, 43.902), (125.351, 43.902)]]), "QA-A"),
        "roads": fc(MultiLineString([[(125.35, 43.90), (125.36, 43.91)],
                                      [(125.35, 43.91), (125.36, 43.90)]]), "QA-B"),
    }
    project_lock = RLock()
    engine = SimpleNamespace(
        projects_root=root, _lock=RLock(), get_layer_geojson=lambda key, **kw: data.get(key),
        _get_project_lock=lambda pid: project_lock,
        generate_parametric_massing_geojson=lambda: {}, get_fused_plots_geojson=lambda: {},
        load_stage_bus_flat=lambda *a: {"00_layer_source_boundary": "synthetic", "04_target_plot": data.get("_lock")},
        get_active_project=lambda: {"name": "Test Project"},
    )
    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_plot_diagnostics", lambda: [{"plot_id": 0}])
    monkeypatch.setattr("src.config.user_settings.load_user_settings", lambda: {})
    monkeypatch.setattr(routes, "get_writable_output_dir", lambda: tmp_path / "exports")
    monkeypatch.setattr(routes, "get_site_city", lambda: "Test City")
    monkeypatch.setattr(routes, "get_site_name", lambda: "Test Site")
    monkeypatch.setattr(routes, "get_author_info", lambda: {})
    monkeypatch.setattr(routes, "get_institution_info", lambda: {})
    monkeypatch.setattr(routes, "_resolve_target_plot", lambda *a, **kw: {"plot_id": 0, "name": "QA"})
    monkeypatch.setattr(routes, "load_stage_output", lambda *a: "SOURCE_ONE")
    monkeypatch.setattr(routes, "save_stage_output", Mock())
    api = FastAPI()

    @api.middleware("http")
    async def bind(request, call_next):
        with bind_project(request.headers.get("x-test-project", "qa-A")):
            return await call_next(request)

    api.include_router(routes.router)
    with TestClient(api) as client:
        yield client, switch, tmp_path, data


def records(client):
    return client.get(BASE + "stage13/artifacts", params={"project_id": "qa-A"}).json()


def post(client, action, **extra):
    return client.post(BASE + action, json={**PROJECT, **extra})


@pytest.mark.parametrize("route", ["stage12/export-docx", "stage13/render-drawing", "stage13/compose-a3",
                                   "stage13/compile-report", "stage13/export-dxf"])
def test_wrong_scope_before_io(app, route):
    client, _, tmp_path, _ = app
    assert post(client, route, project_id="qa-B").status_code == 409
    assert post(client, route, target_plot_id="missing").status_code == 409
    assert not (tmp_path / "exports").exists()


def test_readback_real_dxf_metadata_and_stale_file(app):
    client, switch, tmp_path, _ = app
    assert records(client)["artifacts"] == []
    assert not (tmp_path / "exports").exists()
    result = post(client, "stage13/export-dxf", target_crs="EPSG:32651")
    assert result.status_code == 200, result.text
    item = result.json()
    path = Path(item["output_path"])
    assert path.parent.name == "qa-A"
    assert item["download_url"] == f"/output/deliverables/qa-A/{path.name}"
    assert item["size_bytes"] == path.stat().st_size
    assert item["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert item["acad_version"] == "AC1021"
    assert item["codepage"] == "UTF-8"
    assert item["encoding"] == "utf-8"
    assert list(item["entity_counts"].values()) == [3, 0, 0, 4, 0]
    assert list(item["layer_aci"].values()) == [1, 8, 2, 5, 3]
    assert item["active_layers_exported"] == ["01_BOUNDARY", "04_ROAD_CENTER"]
    assert records(client)["artifacts"][0]["sha256"] == item["sha256"]
    switch("qa-B")
    assert client.get(BASE + "stage13/artifacts?project_id=qa-A").status_code == 409
    other = client.get(BASE + "stage13/artifacts?project_id=qa-B", headers={"x-test-project": "qa-B"})
    assert other.json()["artifacts"] == []
    switch("qa-A")
    path.write_bytes(b"_" * item["size_bytes"])
    assert records(client)["artifacts"] == []
    assert records(client)["invalid_count"] == 1


def test_switch_during_export_prevents_publication(app, monkeypatch):
    client, switch, tmp_path, _ = app
    real = vector_exporter.export_multi_layer_dxf

    def export(**kwargs):
        real(**kwargs)
        switch("qa-B")

    monkeypatch.setattr(vector_exporter, "export_multi_layer_dxf", export)
    assert post(client, "stage13/export-dxf").status_code == 409
    assert not list(tmp_path.rglob("*.dxf"))
    switch("qa-A")
    assert not records(client)["artifacts"]


def test_explicit_edited_body_only_and_receipt(app):
    client, _, _, _ = app
    chapters = [{"title": "QA chapter", "content": "EDITED_NEW"}]
    assert post(client, "stage12/export-docx", content="SOURCE_ONE", chapters=chapters).status_code == 422
    assert post(client, "stage12/export-docx", content="").status_code == 422
    response = post(client, "stage12/export-docx", chapters=chapters)
    assert response.status_code == 200, response.text
    item = response.json()
    text = "\n".join(p.text for p in Document(item["output_path"]).paragraphs)
    assert "EDITED_NEW" in text and "SOURCE_ONE" not in text
    assert item["target_plot_id"] == "0"
    assert records(client)["artifacts"][0]["filename"] == item["filename"]
    assert post(client, "stage12/export-docx", content="new", filename=item["filename"]).status_code == 409
    assert post(client, "stage12/export-docx", content="new", filename="../escape.docx").status_code == 400


def test_empty_or_invalid_dxf_never_overwrites_last_success(app, monkeypatch):
    client, _, _, data = app
    valid = post(client, "stage13/export-dxf").json()
    monkeypatch.setattr(vector_exporter, "export_multi_layer_dxf",
                        lambda output_dxf_path, **kw: Path(output_dxf_path).write_bytes(b"0\nEOF"))
    assert post(client, "stage13/export-dxf").status_code == 422
    data.clear()
    assert post(client, "stage13/export-dxf").status_code == 422
    assert [f["sha256"] for f in records(client)["artifacts"]] == [valid["sha256"]]


def test_drawing_and_a3_have_distinct_receipts_and_owned_sources(app, monkeypatch):
    client, _, tmp_path, _ = app
    monkeypatch.setattr(routes, "_project_base_map", lambda code: Image.new("RGB", (100, 75), "blue"))
    other = tmp_path / "exports" / "deliverables" / "qa-B" / "same.png"
    other.parent.mkdir(parents=True)
    Image.new("RGB", (50, 25), "red").save(other)
    assert post(client, "stage13/compose-a3", image_path=str(other)).status_code == 409
    drawing = post(client, "stage13/render-drawing").json()
    assert drawing["width"] == 100 and drawing["height"] == 75
    a3 = post(client, "stage13/compose-a3", image_path=drawing["output_path"], code="dr_051")
    assert a3.status_code == 200, a3.text
    assert (a3.json()["width"], a3.json()["height"]) == (2240, 1584)
    assert [x["kind"] for x in records(client)["artifacts"]] == ["a3", "drawing"]


def test_report_job_only_publishes_after_saved_result(app, monkeypatch):
    client, _, _, _ = app
    submitted = {}

    def submit(name, category, fn):
        submitted["run"] = fn
        return {"job_id": "qa"}

    monkeypatch.setattr(routes, "get_job_manager", lambda: SimpleNamespace(submit_job=submit))
    result = post(client, "stage13/compile-report", mode="light", guideline_draft="EDITED_NEW")
    assert result.json()["project_id"] == "qa-A"
    assert records(client)["artifacts"] == []
    actual = submitted["run"](Mock())
    assert actual["kind"] == "report"
    assert "EDITED_NEW" in "\n".join(p.text for p in Document(actual["output_path"]).paragraphs)
    assert records(client)["artifacts"][0]["filename"] == actual["filename"]

def test_locked_plot_switch_before_and_during_export_does_not_publish(app, monkeypatch):
    client, _, tmp_path, data = app
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_plot_diagnostics",
                        lambda: [{"plot_id": 0}, {"plot_id": 7}])
    data["_lock"] = {"plot_id": 7}
    assert post(client, "stage12/export-docx", content="stale").status_code == 409
    assert post(client, "stage13/export-dxf").status_code == 409
    data["_lock"] = {"plot_id": 0}
    export = vector_exporter.export_multi_layer_dxf

    def rotate(**kwargs):
        export(**kwargs)
        data["_lock"] = {"plot_id": 7}

    monkeypatch.setattr(vector_exporter, "export_multi_layer_dxf", rotate)
    assert post(client, "stage13/export-dxf").status_code == 409
    assert not list(tmp_path.rglob("*.dxf"))
    assert not list(tmp_path.rglob("*.docx"))
    assert records(client)["artifacts"] == []


def test_docx_first_export_only_creates_the_active_ledger(app):
    client, _, tmp_path, _ = app
    project = tmp_path / "projects" / "qa-A"
    ledger = project / "delivery-receipts"
    project.rmdir()  # The private fixture pre-creates empty directories; real cold start does not.
    assert records(client)["artifacts"] == []
    assert not project.exists()
    assert post(client, "stage12/export-docx", project_id="qa-B", target_plot_id=None, content="wrong").status_code == 409
    assert post(client, "stage12/export-docx", target_plot_id=None, content="").status_code == 422
    assert not project.exists()
    result = post(client, "stage12/export-docx", target_plot_id=None, content="COLD_START")
    assert result.status_code == 200, result.text
    item = result.json()
    path = Path(item["output_path"])
    assert "COLD_START" in "\n".join(p.text for p in Document(path).paragraphs)
    assert item["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert records(client)["artifacts"] == [{k: v for k, v in item.items() if k not in {"title", "docx_path"}}]
    assert list(project.iterdir()) == [ledger]
    assert len(list(ledger.iterdir())) == 1
    assert not (project.parent / "qa-B" / "delivery-receipts").exists()


@pytest.mark.parametrize("change", ["switch", "return", "project_link", "ledger_link"])
def test_docx_cold_export_rejects_stale_or_redirected_workspaces(app, monkeypatch, change):
    import os

    client, switch, tmp_path, _ = app
    project = tmp_path / "projects" / "qa-A"
    project.rmdir()
    original = routes.generate_official_word_doc

    def changed(**kwargs):
        doc = original(**kwargs)
        if change in ("switch", "return"):
            switch("qa-B")
            if change == "return":
                switch("qa-A")
                registry = project.parent / "registry.json"
                stamp = registry.stat().st_mtime_ns + 1_000_000_000
                os.utime(registry, ns=(stamp, stamp))
        else:
            # Model a Windows junction without creating links or requiring elevated privileges.
            link = project if change == "project_link" else project / "delivery-receipts"
            real = Path.is_junction
            monkeypatch.setattr(Path, "is_junction", lambda path: path == link or real(path))
        return doc

    monkeypatch.setattr(routes, "generate_official_word_doc", changed)
    assert post(client, "stage12/export-docx", target_plot_id=None, content="stale").status_code == 409
    assert not project.exists()
    assert not list(tmp_path.rglob("*.docx"))
    assert not list(tmp_path.rglob("delivery-receipts"))


def test_receipts_filter_on_plot_before_deduplicating_kinds(app, monkeypatch):
    client, switch, tmp_path, data = app
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_plot_diagnostics", lambda: [
        {"name": "Same", "plot_id": 0}, {"name": "Same", "plot_id": 7},
    ])

    def history(target):
        reply = client.get(BASE + "stage13/artifacts", params={"project_id": "qa-A", "target_plot_id": target})
        assert reply.status_code == 200
        return reply.json()

    def export(target, filename):
        data["_lock"] = None if target is None else {"name": "Same", "plot_id": target, "project_id": "qa-A"}
        response = post(client, "stage12/export-docx", filename=filename, target_plot_id=target,
                        content="## Chapter\nCurrent draft " + filename)
        assert response.status_code == 200, response.text
        result = response.json()
        outfile = Path(result["output_path"])
        assert outfile.is_relative_to(tmp_path) and result["sha256"] == hashlib.sha256(outfile.read_bytes()).hexdigest()
        assert filename in "\n".join(p.text for p in Document(outfile).paragraphs)
        return result

    project = export(None, "whole.docx")
    assert history("")["artifacts"][0]["sha256"] == project["sha256"]
    zero = export(0, "zero.docx")
    assert history("0")["artifacts"][0]["sha256"] == zero["sha256"]
    seven = export(7, "seven.docx")
    assert records(client)["artifacts"][0]["sha256"] == seven["sha256"]  # Unscoped overview.
    assert history("7")["artifacts"][0]["sha256"] == seven["sha256"]
    data["_lock"] = {"project_id": "qa-A", "name": "Same", "plot_id": 0}
    assert [r["sha256"] for r in history("0")["artifacts"]] == [zero["sha256"]]
    assert client.get(BASE + "stage13/artifacts?project_id=qa-A&target_plot_id=7").status_code == 409
    assert client.get(BASE + "stage13/artifacts?project_id=qa-A&target_plot_id=missing").status_code == 409
    assert post(client, "stage12/export-docx", target_plot_id="7", content="stale").status_code == 409
    data["_lock"] = None
    assert client.get(BASE + "stage13/artifacts?project_id=qa-A&target_plot_id=0").status_code == 409
    assert [r["sha256"] for r in history("")["artifacts"]] == [project["sha256"]]
    Path(seven["output_path"]).write_bytes(b"obsolete test data")
    data["_lock"] = {"project_id": "qa-A", "name": "Same", "plot_id": 7}
    assert history("7")["artifacts"] == [] and history("7")["invalid_count"] == 1
    assert len(list((tmp_path / "projects" / "qa-A" / "delivery-receipts").glob("*.json"))) == 3
    # Legacy receipts without explicit ownership cannot certify a whole-project export.
    import json
    ledger = tmp_path / "projects" / "qa-A" / "delivery-receipts"
    marker = next(f for f in ledger.glob("*.json") if json.loads(f.read_text(encoding="utf8"))["filename"] == "whole.docx")
    entry = json.loads(marker.read_text(encoding="utf8"))
    del entry["target_plot_id"]
    marker.write_text(json.dumps(entry), encoding="utf8")
    data["_lock"] = None
    assert history("")["artifacts"] == [] and history("")["invalid_count"] == 1
    assert Path(project["output_path"]).is_file()
    switch("qa-B")
    assert client.get(BASE + "stage13/artifacts?project_id=qa-A&target_plot_id=0").status_code == 409
