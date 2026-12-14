"""Official downstream scores must come from the current Stage 05 parcel cohort."""
from copy import deepcopy
import json

import pytest

from desktop.backend.routers import diagnosis as api
from src.engines import site_diagnostic_engine as site
from src.workflow import stage_data_bus
from test_diagnosis_ownership import PID, scene  # noqa: F401


@pytest.fixture
def scored(scene, monkeypatch):
    engine, db, registry = scene
    db.execute("UPDATE plots SET name='same'")
    monkeypatch.setattr(site, "uses_demo_site", lambda: False)
    monkeypatch.setattr(site, "get_default_plot_name", lambda: "")
    monkeypatch.setattr(site, "get_site_config", lambda: {})
    monkeypatch.setattr(engine, "list_projects", lambda: [{"project_id": PID}])
    engine.registry_path.read_text = lambda encoding: json.dumps({
        "active_project_id": registry.id, "projects": {PID: {"project_id": PID}},
    })
    result = api.compute_ahp_mpi({"project_id": PID, "weights": {"green_svf": 1}})
    assert result["status"] == "ok"
    expected = {r["plot_id"]: r["mpi_score"] for r in result["ranking"]}
    assert expected[0] != expected[1]
    return engine, db, registry, expected


def test_same_name_different_ids_and_lock(scored):
    _, _, _, scores = scored
    target, rows = site.resolve_project_plot("same", 0)
    assert {p["plot_id"]: p["mpi_score"] for p in rows} == scores
    assert target["mpi_score"] == scores[0]
    assert site.resolve_project_plot(plot_id="1")[0]["mpi"] == scores[1]
    assert site.resolve_project_plot("same")[0]["mpi_score"] is None
    assert site.resolve_project_plot()[0]["mpi_score"] is None
    api.lock_target_plot({"project_id": PID, "plot_id": 0})
    assert site.resolve_project_plot()[0]["mpi_score"] == scores[0]
    assert site.resolve_project_plot(plot_id=1)[0]["mpi_score"] == scores[1]


def test_unscoped_estimates_and_locks_never_qualify(scored, monkeypatch):
    engine, db, _, _ = scored
    candidates = [{"name": "same", "plot_id": i, "mpi_score": 57, "mpi": 61} for i in (0, 1)]
    old = {"name": "same", "plot_id": 0, "mpi_score": 82, "mpi": 82, "metrics": {"mpi": 62, "gvi": 0}}
    bus = {"05_mpi_ranking": [{"name": "same", "plot_id": 1, "project_id": "other", "mpi_score": 87}],
           "04_target_plot": old}
    monkeypatch.setattr(stage_data_bus, "get_stage_bus", lambda: bus)
    monkeypatch.setattr(site, "get_plot_diagnostics", lambda: candidates)
    before = engine.load_stage_bus_flat(PID)
    geometry = db.execute("SELECT ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall()
    target, rows = site.resolve_project_plot(plot_id=0)
    assert target["mpi"] is target["mpi_score"] is None and all(r["mpi_score"] is None for r in rows)
    assert target["metrics"] == {"gvi": 0}
    assert candidates[0]["mpi"] == 61 and old["metrics"]["mpi"] == 62
    assert engine.load_stage_bus_flat(PID) == before
    assert db.execute("SELECT ST_AsWKB(geom) FROM plots ORDER BY plot_id").fetchall() == geometry


def test_wrong_ownership_or_changed_cohort_is_all_or_none(scored, monkeypatch):
    engine, _, _, _ = scored
    valid = engine.load_stage_bus_flat(PID)
    bus = {}
    monkeypatch.setattr(stage_data_bus, "get_stage_bus", lambda: bus)
    monkeypatch.setattr(site, "_published_ranking", lambda *_: bus["05_mpi_ranking"])
    for key, value in (
        ("project_id", "other"), ("active_project_id", "other"), ("project_version", 2),
        ("diagnosis_stamp", "old"), ("observation_schema", "unknown"), ("plot_id", None), ("plot_id", 1), ("plot_id", False),
        ("observation_id", "old"), ("rank", 2), ("mpi_score", None), ("mpi_score", float("inf")),
        ("comparable", False), ("simulated", True), ("missing_metrics", ["gvi"]), ("radar", {}),
    ):
        bus.update(deepcopy(valid))
        bus["05_mpi_ranking"][0][key] = value
        target, rows = site.resolve_project_plot(plot_id=0)
        assert target["mpi_score"] is None and all(r["mpi_score"] is None for r in rows), key
    bus.update(deepcopy(valid))
    bus["05_mpi_ranking"].pop()
    assert site.resolve_project_plot(plot_id=0)[0]["mpi_score"] is None


def test_registry_data_and_weight_changes_expire_prior_scores(scored, monkeypatch):
    engine, db, registry, _ = scored
    api.lock_target_plot({"project_id": PID, "plot_id": 0})
    old = deepcopy(stage_data_bus.get_stage_bus())
    registry.id = "other"
    assert site.resolve_project_plot()[0]["mpi"] is None
    registry.id = PID
    registry.stamp += 1
    assert site.resolve_project_plot(plot_id=0)[0]["mpi"] is None
    registry.stamp -= 1
    db.execute("UPDATE gvi SET gvi=20 WHERE lon>104.05")
    assert site.resolve_project_plot(plot_id=0)[0]["mpi"] is None
    db.execute("UPDATE gvi SET gvi=30 WHERE lon>104.05")
    api.compute_ahp_mpi({"project_id": PID, "weights": {"far_gap": 1}})
    monkeypatch.setattr(stage_data_bus, "get_stage_bus", lambda: old)
    assert site.resolve_project_plot(plot_id=0)[0]["mpi"] is None
    monkeypatch.setattr(engine, "get_project_version", lambda _: 9)
    assert site.resolve_project_plot(plot_id=0)[0]["mpi"] is None


def test_mid_read_switch_and_unverifiable_registry(scored, monkeypatch):
    engine, _, registry, _ = scored
    read = site._published_ranking

    def changed(engine, pid):
        registry.stamp += 1
        return read(engine, pid)

    monkeypatch.setattr(site, "_published_ranking", changed)
    assert site.resolve_project_plot(plot_id=0)[0]["mpi"] is None
    engine.registry_path.read_text = lambda encoding: "bad json"
    assert site.resolve_project_plot(plot_id=0)[0]["mpi"] is None
