"""Completion follows current evidence, not the mere presence of Stage 04/05 keys."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop.backend.routers import diagnosis, system
from src.workflow import stage_data_bus
from test_diagnosis_ownership import PID, LOCK, scene  # noqa: F401
from test_plot_observations import complete


def setup_scene(scene, monkeypatch):
    engine, db, registry = scene
    engine._connections = {PID: db}
    engine.registry_path.read_text = lambda encoding: json.dumps({
        "active_project_id": registry.id, "projects": {PID: {"project_id": PID}},
    })
    monkeypatch.setattr(engine, "analyze_full_network_syntax", lambda **kw: {"summary": {
        "total_segments": 2, "project_version": 1,
    }})
    return engine, db, registry


def progress():
    return system.read_stage_bus(diagnosis_only=True, project_id=PID, project_version=1)["stages"]


def test_lock_and_missing_layers_never_finish_both_stages(scene, monkeypatch):
    engine, db, _ = setup_scene(scene, monkeypatch)
    db.execute("DELETE FROM gvi; DELETE FROM traffic; DELETE FROM poi")
    locked = diagnosis.lock_target_plot(LOCK)["target_plot"]
    assert locked["mpi_score"] is None
    before = engine.load_stage_bus_flat(PID)
    report = system.read_stage_bus()
    assert not report["stages"]["04"]["completed"]
    assert not report["stages"]["05"]["completed"]
    assert report["stage_bus"]["04_target_plot"] == locked
    assert "05" not in report["completed_stages"]
    assert "待补" in progress()["05"]["reason"]
    assert engine.load_stage_bus_flat(PID) == before


def test_real_receipts_and_verified_zero(scene, monkeypatch):
    engine, db, _ = setup_scene(scene, monkeypatch)
    complete(db)
    assert not progress()["05"]["completed"]
    diagnosis.run_spatial_syntax({})
    assert progress()["04"]["completed"] and not progress()["05"]["completed"]
    result = diagnosis.compute_ahp_mpi({"project_id": PID, "weights": {"green_svf": 1}})
    assert result["comparable"] is True
    assert all(x["completed"] for x in progress().values())
    # Boundary value of a verified numerical score, not a missing value.
    rows = result["ranking"]
    rows[1]["mpi_score"] = 0
    stage_data_bus.save_stage_output("05", "mpi_ranking", rows)
    before = engine.load_stage_bus_flat(PID)
    assert all(x["completed"] for x in progress().values())
    assert {"04", "05"} <= set(system.read_stage_bus()["completed_stages"])
    assert engine.load_stage_bus_flat(PID) == before
    db.execute("DELETE FROM gvi WHERE lon<104.05")
    assert progress()["04"]["completed"] and not progress()["05"]["completed"]
    db.execute("DELETE FROM road_syntax_v2")
    assert not progress()["04"]["completed"]


def test_one_complete_and_no_foreign_or_simulated_receipts(scene, monkeypatch):
    _, db, registry = setup_scene(scene, monkeypatch)
    complete(db)
    request = {"project_id": PID, "weights": {"green_svf": 1}}
    diagnosis.compute_ahp_mpi({**request, "overrides": {"0": {"gvi": 0}}})
    assert not progress()["05"]["completed"]
    diagnosis.compute_ahp_mpi(request)
    checked = progress()
    assert not checked["04"]["completed"] and checked["05"]["completed"]
    registry.stamp += 1
    assert not progress()["05"]["completed"]
    diagnosis.run_spatial_syntax({})
    diagnosis.compute_ahp_mpi(request)
    registry.id = "other"
    assert not any(system.read_stage_bus()["stages"][c]["completed"] for c in ("04", "05"))


def test_summary_is_small_scoped_and_does_not_change_the_legacy_endpoint(scene, monkeypatch):
    setup_scene(scene, monkeypatch)
    diagnosis.lock_target_plot(LOCK)
    app = FastAPI()
    app.include_router(system.router)
    app.dependency_overrides[system.verify_session_token] = lambda: True
    path = "/api/v1/system/stage-bus"
    params = {"diagnosis_only": "true", "project_id": PID, "project_version": 1}
    with TestClient(app) as c:
        full = c.get(path).json()
        assert full["active_project_id"] == PID and "04_target_plot" in full["stage_bus"]
        summary = c.get(path, params=params).json()
        assert set(summary) == {"stages"} and set(summary["stages"]) == {"04", "05"}
        assert all(set(row) == {"completed", "reason"} for row in summary["stages"].values())
        assert PID not in json.dumps(summary)
        assert c.get(path, params={**params, "project_version": 2}).status_code == 409
        assert c.get(path, params={**params, "project_id": "other"}).status_code == 409
        assert c.get(path, params={"diagnosis_only": True}).status_code == 422


def test_missing_sample_text_matches_the_verified_summary(scene, monkeypatch):
    engine, db, _ = setup_scene(scene, monkeypatch)
    complete(db)
    assert progress()["05"] == {"completed": False, "reason": "MPI 待评估"}
    # Measured zero is valid. One parcel loses just its samples, not the whole layer.
    db.execute("DELETE FROM gvi WHERE lon<104.05; DELETE FROM nlp")
    diagnosis.lock_target_plot(LOCK)
    request = {"project_id": PID, "weights": {"green_svf": 1, "syntax_access": 1}}
    result = diagnosis.compute_ahp_mpi(request)
    assert result["status"] == "missing_data" and not result["ranking"]
    assert set(result["missing_metrics"]) == {"gvi_mean", "svf_mean", "nlp_sentiment_mean"}
    before = engine.load_stage_bus_flat(PID)
    step = progress()["05"]
    assert not step["completed"] and "待补数据" in step["reason"]
    for s in (result["message"], step["reason"]):
        assert all(x in s for x in ("绿视率", "天空开敞度", "舆情"))
        assert not any(key in s for key in result["missing_metrics"])
    assert engine.load_stage_bus_flat(PID) == before


def test_missing_layers_have_one_human_label_each(scene, monkeypatch):
    _, db, _ = setup_scene(scene, monkeypatch)
    complete(db)
    db.execute("DELETE FROM gvi; DELETE FROM traffic; DELETE FROM poi")
    diagnosis.lock_target_plot(LOCK)
    data = diagnosis.compute_ahp_mpi({"project_id": PID, "weights": {"green_svf": 1, "traffic_access": 1,
                                                                     "poi_vitality": 1}})
    assert set(data["missing_layers"]) == {"poi", "traffic", "gvi"}
    for text in (data["message"], progress()["05"]["reason"]):
        assert all(text.count(name) == 1 for name in ("兴趣点", "交通流量", "绿视率", "天空开敞度"))
        assert not any(key in text for key in data["missing_layers"] + data["missing_metrics"])


def test_never_echo_unknown_field_names_in_a_message(scene, monkeypatch):
    engine, db, _ = setup_scene(scene, monkeypatch)
    complete(db)
    model = engine.compute_ahp_mpi({"green_svf": 1}, project_id=PID)
    model.update(ranking=[], missing_metrics=["synthetic_new_column", "synthetic_new_column", "another_raw_key"])
    monkeypatch.setattr(engine, "compute_ahp_mpi", lambda **kw: model)
    result = diagnosis.compute_ahp_mpi({"project_id": PID, "weights": {"green_svf": 1}})
    assert result["status"] == "missing_data" and len(result["missing_metrics"]) == 3
    assert result["message"].count("其他必要数据") == 1
    assert not any(key in result["message"] for key in result["missing_metrics"])
    assert progress()["05"] == {"completed": False, "reason": "MPI 待评估"}


def test_absent_or_stale_observations_do_not_invent_missing_samples(scene, monkeypatch):
    engine, db, _ = setup_scene(scene, monkeypatch)
    complete(db)
    diagnosis.lock_target_plot(LOCK)
    assert progress()["05"]["reason"] == "MPI 待评估"
    db.execute("DELETE FROM plots")
    assert progress()["05"]["reason"] == "MPI 待评估"
    engine._connections.clear()
    assert progress()["05"]["reason"] == "MPI 待评估"
