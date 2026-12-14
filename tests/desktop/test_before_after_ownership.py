"""Versioned Stage 10 ownership and media checks with real, isolated DuckDB files."""

import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace

import duckdb
from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.main import create_app
from src.core import runtime_adapter
from src.workflow.stage_data_bus import save_stage_output

DEFAULT = "changchun_default"
COMPARE = "/api/v1/aigc/stage10/before-after"
PROFILE = "/api/v1/aigc/stage10/profile"


def comparison_workspace(tmp_path: Path, monkeypatch):
    """Create only the two tables touched by comparison, without GIS or any online services."""
    root = tmp_path / "projects"
    root.mkdir(exist_ok=True)
    plots = [{"plot_id": "P1", "name": "North"}, {"plot_id": "P2", "name": "South"}]
    registry = {"projects": {}}
    lock = RLock()

    def db(project):
        return duckdb.connect(str(root / project / "workspace.duckdb"))

    def sync(project):
        with db(project) as conn:
            conn.execute("CREATE OR REPLACE TABLE plots (plot_id VARCHAR, name VARCHAR, geom VARCHAR)")
            conn.executemany("INSERT INTO plots VALUES (?, ?, 'keep')", [(p["plot_id"], p["name"]) for p in plots])

    def switch(project):
        (root / project).mkdir(exist_ok=True)
        if project not in registry["projects"]:
            registry["projects"][project] = {"project_id": project}
            with db(project) as conn:
                conn.execute("CREATE TABLE stage_bus (stage_code VARCHAR, key VARCHAR, payload_json VARCHAR, "
                             "updated_at DOUBLE, PRIMARY KEY(stage_code,key))")
            sync(project)
        registry["active_project_id"] = project
        (root / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
        runtime_adapter.set_active_project_id(project, clear_cache=False)

    def save(stage, key, value, project):
        with db(project) as conn:
            conn.execute("INSERT OR REPLACE INTO stage_bus VALUES (?,?,?,0)", [stage, key, json.dumps(value)])

    def load(project):
        with db(project) as conn:
            return {f"{s}_{k}": json.loads(v) for s, k, v in conn.execute(
                "SELECT stage_code,key,payload_json FROM stage_bus").fetchall()}

    engine = SimpleNamespace(
        projects_root=root, _lock=lock, _get_project_lock=lambda pid: lock, _connections={},
        get_active_project=lambda: {"project_id": registry["active_project_id"]},
        ensure_project_initialized=lambda pid: {"tables": {"plots": len(plots)}},
        build_fused_plots_table=lambda pid: plots, save_stage_bus_item=save, load_stage_bus_flat=load,
        db=db, sync=sync, switch=switch, plots=plots,
    )
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime_adapter, "_PROJECT_STATES", {})
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", DEFAULT)
    monkeypatch.setattr("src.workflow.stage_data_bus.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.routers.detail_aigc.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("desktop.backend.main.get_writable_output_dir", lambda: tmp_path)
    monkeypatch.setattr("src.core.spatial_engine_v2.get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_plot_diagnostics", lambda: plots)
    monkeypatch.setattr("src.engines.site_diagnostic_engine.get_site_config", lambda: {})
    switch(DEFAULT)
    return engine


def _offline(tmp_path, monkeypatch):
    monkeypatch.delenv("UD_SESSION_TOKEN", raising=False)

    def reject(*args, **kwargs):
        raise AssertionError("No network in comparison tests")

    monkeypatch.setattr("requests.sessions.Session.request", reject)
    return comparison_workspace(tmp_path, monkeypatch), TestClient(create_app())


def _photo(tmp_path, project, filename):
    path = tmp_path / "aigc" / project / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (10, 8)).save(path)
    return "/output/" + path.relative_to(tmp_path).as_posix()


def test_strict_owner_zero_same_name_replacement_and_legacy(tmp_path, monkeypatch):
    engine, session = _offline(tmp_path, monkeypatch)
    with session as client:
        engine.plots[0]["plot_id"] = 0
        engine.switch("one")
        old = {"origin": "project", "plot_name": "North", "after_url": "/legacy.png"}
        engine.save_stage_bus_item("10", "before_after_North", old, "one")
        engine.save_stage_bus_item("10", "before_after", old, "one")
        owner = {"project_id": "one", "plot_id": 0, "plot_name": "North"}
        a = _photo(tmp_path, "one", "aigc_42_a.png")
        b = _photo(tmp_path, "one", "uploads/ref_1_现状.png")
        post = {**owner, "after_url": a + "?token=short-lived", "before_image_url": b + "?v=5",
                "far_before": 1, "far_after": 1.5}
        for query in ({}, {"plot_name": "North"}, owner):
            response = client.get(COMPARE, params=query).json()
            assert response["origin"] == "unbound" and response["after_url"] is None
        assert client.post(COMPARE, json=post).status_code == 409
        save_stage_output("04", "target_plot", engine.plots[0])
        for key in ("plot_id", "project_id"):
            assert client.post(COMPARE, json={k: v for k, v in post.items() if k != key}).status_code == 422
        assert client.post(COMPARE, json={**post, "plot_id": " "}).status_code == 409
        assert client.post(COMPARE, json={**post, "plot_id": False}).status_code == 422
        res = client.post(COMPARE, json=post)
        assert res.status_code == 200, res.text
        pair = res.json()
        assert pair["after_url"] == pair["after_image_url"] == a
        assert pair["before_url"] == pair["before_image_url"] == b
        assert pair["plot_id"] == "0" and pair["project_id"] == "one" and pair["origin"] == "project"
        assert pair["deltas"] == {"far_delta": 0.5}
        stored = engine.load_stage_bus_flat("one")
        assert stored["10_before_after"] == stored["10_before_after_North"] == old
        record = stored["10_comparison_v2:0"]
        assert record["before_id"] == "uploads/ref_1_现状.png" and record["after_id"] == "aigc_42_a.png"
        assert not any(s in str(record) for s in ("?", "short-lived", "/output/"))
        assert client.get(PROFILE, params=owner).json()["before_after"] == pair
        assert client.get(PROFILE, params={"plot_name": "North"}).json()["before_after"]["origin"] == "unbound"
        with engine.db("one") as conn:
            assert conn.execute("SELECT DISTINCT geom FROM plots").fetchall() == [("keep",)]
        # Exact IDs only, even when one historic name gets reused by another parcel.
        engine.plots[0] = {"plot_id": "C", "name": "North"}
        engine.sync("one")
        save_stage_output("04", "target_plot", engine.plots[0])
        new_owner = {**owner, "plot_id": "C"}
        assert client.get(PROFILE, params=new_owner).json()["before_after"]["after_url"] is None
        assert client.post(COMPARE, json=post).status_code == 409
        engine.save_stage_bus_item("10", "comparison_v2:C", record, "one")
        assert client.get(COMPARE, params=new_owner).json()["origin"] == "unbound"
        assert engine.load_stage_bus_flat("one")["10_comparison_v2:0"] == record


def test_live_registry_and_project_media_only(tmp_path, monkeypatch):
    engine, session = _offline(tmp_path, monkeypatch)
    with session as client:
        engine.switch("one")
        save_stage_output("04", "target_plot", engine.plots[0])
        owner = {"project_id": "one", "plot_id": "P1", "plot_name": "North"}
        url = _photo(tmp_path, "one", "aigc_1_good.png")
        other = _photo(tmp_path, "two", "aigc_1_good.png")
        for invalid in (other, "/output/aigc/aigc_1_good.png", "https://example.invalid" + url,
                        "/output/aigc/one/../two/aigc_1_good.png", "/output/aigc/one/missing.png",
                        "/output/aigc/one/%2e%2e%2ftwo/aigc_1_good.png", "/output/aigc/one/some.json"):
            assert client.post(COMPARE, json={**owner, "after_url": invalid}).status_code == 422
        assert "10_comparison_v2:P1" not in engine.load_stage_bus_flat("one")
        with engine.db("one") as live:
            engine._connections["one"] = live
            assert client.post(COMPARE, json={**owner, "after_url": url}).status_code == 200
            assert live.execute("SELECT 1").fetchone() == (1,)
            engine._connections.clear()
        original = engine.load_stage_bus_flat("one")
        engine.switch("two")
        save_stage_output("04", "target_plot", engine.plots[0])
        with runtime_adapter.bind_project("one"):  # middleware bound before an intervening switch
            assert client.post(COMPARE, json={**owner, "after_url": url}).status_code == 409
        assert client.post(COMPARE, json={**owner, "after_url": url}).status_code == 409
        assert "10_comparison_v2:P1" not in engine.load_stage_bus_flat("two")
        assert engine.load_stage_bus_flat("one") == original
        assert client.get(COMPARE, params={**owner, "project_id": "two"}).json()["after_url"] is None
        engine.switch("one")
        runtime_adapter.set_state("stage_bus", {})
        assert client.get(COMPARE, params=owner).json()["after_url"] == url


def test_metrics_follow_only_their_own_picture(tmp_path, monkeypatch):
    engine, session = _offline(tmp_path, monkeypatch)
    with session as client:
        engine.switch("one")
        save_stage_output("04", "target_plot", engine.plots[0])
        owner = {"project_id": "one", "plot_id": "P1", "plot_name": "North"}
        a, b, c = [_photo(tmp_path, "one", f"{letter}.png") for letter in "ABC"]
        original = client.post(COMPARE, json={
            **owner, "before_url": a, "after_url": b, "far_before": 0, "far_after": 2.5,
        }).json()
        assert original["deltas"] == {"far_delta": 2.5}
        same = client.post(COMPARE, json={**owner, "after_url": b + "?token=new"}).json()
        assert same == original
        changed = client.post(COMPARE, json={**owner, "after_url": c}).json()
        assert changed["before_metrics"] == {"far": 0}
        assert changed["after_metrics"] == changed["deltas"] == {}
        assert "far_after" not in engine.load_stage_bus_flat("one")["10_comparison_v2:P1"]
        fresh = client.post(COMPARE, json={**owner, "after_url": b, "far_after": 0}).json()
        assert fresh["deltas"] == {"far_delta": 0}
        (tmp_path / "aigc" / "one" / "B.png").rename(tmp_path / "aigc" / "one" / "absent.png")
        missing = client.get(COMPARE, params=owner).json()
        assert missing["after_url"] is None and missing["before_url"] == a
        assert missing["after_metrics"] == missing["deltas"] == {}
