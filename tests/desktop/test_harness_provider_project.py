"""Real project-scope R0 route with an isolated Chengdu-coordinate synthetic survey, no cloud or keys."""
import json
from collections import OrderedDict
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop.backend.harness_r0 import provider as provider_module, scope
from desktop.backend.harness_r0.provider import ConfiguredProvider, RelayProvider
from desktop.backend.routers import harness_r0 as api
from src.core import runtime_adapter, spatial_engine_v2 as spatial


PREFIX = "/api/v1/harness-r0"
PID = "chengdu_walk_qa"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "qa-only")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.config.user_settings._load_raw_user_settings", lambda: {})
    for key in ("LLM_API_URL", "UD_LLM_MODEL", "LLM_MODEL", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    engine._project_dir(PID)
    monkeypatch.setattr(scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(api, "_runs", OrderedDict())
    db = engine._get_connection(PID)
    db.execute("""
        CREATE TABLE boundary AS SELECT 1 AS id,'scope' AS name,ST_MakeEnvelope(104.08,30.665,104.10,30.68) AS geom;
        CREATE TABLE buildings AS SELECT 2 AS bldg_id,ST_MakeEnvelope(104.087,30.674,104.088,30.675) AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR,key VARCHAR,payload_json VARCHAR);
    """)
    rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_boundary',?)",
               [json.dumps(dict(origin="explicit_import", count=1, revision=rev))])
    db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_buildings',?)",
               [json.dumps(dict(origin="explicit_import", file="synthetic-buildings.geojson", count=1))])
    body = dict(project_id=PID, project_version=engine.get_project_version(PID), boundary_revision=rev,
                skill_id="renewal_variants", mode="configured_model", confirm_brief=True,
                brief={"goal": "private-planning-target"})
    app = FastAPI()
    app.include_router(api.router)
    try:
        with TestClient(app, headers={"X-UD-Token": "qa-only"}, raise_server_exceptions=False) as client:
            yield client, body, db
    finally:
        db.close()


def survey():
    coords = {"gate_a": [104.087, 30.670], "gate_b": [104.088, 30.670],
              "turn_a": [104.087, 30.6697], "turn_b": [104.088, 30.6697]}
    nodes = [{"node_ref": key, "level": 0, "geometry": {"type": "Point", "coordinates": xy}} for key, xy in coords.items()]
    edges = [{"edge_ref": "ed" + str(i), "level": 0, "bidirectional": True, "from_ref": a, "to_ref": b,
              "geometry": {"type": "LineString", "coordinates": [coords[a], coords[b]]},
              "access_status": "verified", "open_conditions": "always"}
             for i, (a, b) in enumerate([("gate_a", "turn_a"), ("turn_a", "turn_b"), ("turn_b", "gate_b")])]
    geoms = {"gate_a": nodes[0]["geometry"], "gate_b": nodes[1]["geometry"],
             "corridor_1": {"type": "Polygon", "coordinates": [[
                 [104.0869, 30.6699], [104.0881, 30.6699], [104.0881, 30.6701],
                 [104.0869, 30.6701], [104.0869, 30.6699]]]}}
    features = [{"type": "Feature", "geometry": geom, "properties": {
        "feature_ref": key, "kind": "gate" if key.startswith("gate") else "corridor",
        "verified": True, "access": "open", "open_conditions": "always"}} for key, geom in geoms.items()]
    return {"source_ref": "private-survey-reference", "human_verified": True,
            "features": {"type": "FeatureCollection", "features": features},
            "walk_network": {"crs": "EPSG:4326", "nodes": nodes, "edges": edges},
            "walk_request": {"start_ref": "gate_a", "end_ref": "gate_b", "time": "09:00"}}


def create(client, body):
    result = client.post(PREFIX + "/runs", json=body)
    assert result.status_code == 200, result.text
    run = result.json()
    return PREFIX + "/runs/" + run["run_ref"], run


def local(monkeypatch):
    monkeypatch.setenv("LLM_API_URL", "http://127.0.0.1:11434/v1/chat/completions")
    monkeypatch.setenv("UD_LLM_MODEL", "qa-local")


def propose(ref, a="gate_a", b="gate_b", c="corridor_1"):
    return {"scope_ref": ref, "mode": "full_proposal", "variants": [
        {"label": "A", "actions": [{"op": "open_existing_gate", "feature_ref": a}]},
        {"label": "B", "actions": [{"op": "connect", "start_ref": a, "end_ref": b,
                                    "corridor_ref": c, "width_m": 2.5}]}]}


@pytest.mark.parametrize("meta", [None, {"file": "synthetic-buildings.geojson", "count": 2}])
def test_missing_or_mismatched_building_source_stops_before_provider(site, meta):
    client, body, db = site
    db.execute("DELETE FROM stage_bus WHERE key='layer_source_buildings'")
    if meta is not None:
        db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_buildings',?)", [json.dumps(meta)])
    response = client.post(PREFIX + "/runs", json={**body, "mode": "manual"})
    assert response.status_code == 422


def test_no_provider_manual_without_survey(site):
    client, body, _ = site
    assert not client.get(PREFIX + "/skills").json()["configured_model_available"]
    assert client.post(PREFIX + "/runs", json=body).status_code == 409
    uri, run = create(client, {**body, "mode": "manual"})
    assert len(run["feature_catalog"]) == 1
    anchor = run["feature_catalog"][0]
    assert anchor["kind"] == "building" and anchor["verified"] is False
    prop = {"scope_ref": run["scope_ref"], "mode": "full_proposal", "variants": [
        {"label": label, "actions": [{"op": op, "feature_ref": anchor["feature_ref"]}]}
        for label, op in [("A", "repair"), ("B", "reuse")]]}
    result = client.post(uri + "/preview", json={"proposal": prop}).json()
    assert result["status"] == "insufficient_data"
    assert all(r["reason_code"] == "PROTECTION_UNVERIFIED" for r in result["action_receipts"])
    assert result["variants"][0]["metrics"]["baseline_distance_m"] is None


def test_no_provider_manual_with_survey(site):
    client, body, _ = site
    uri, run = create(client, {**body, "mode": "manual", "site_data": survey()})
    pre = client.post(uri + "/preview", json={"proposal": propose(run["scope_ref"])}).json()
    assert pre["status"] == "ok", pre
    metrics = pre["variants"][1]["metrics"]
    assert 160 < metrics["baseline_distance_m"] < 165 and 94 < metrics["conditional_distance_m"] < 99
    assert metrics["walk_distance_m"] == metrics["baseline_distance_m"]
    combined = client.post(uri + "/composite", json={"artifact_ref": pre["artifact_ref"],
                                                      "selected_action_refs": ["B1"]}).json()
    assert combined["status"] == "ok", combined
    payload = {key: combined[key] for key in ("artifact_ref", "action_set_sha256")}
    assert client.post(uri + "/save", json={**payload, "human_confirmed": True}).json()["saved"]
    assert client.get(uri + "/exports/gpkg").content[:2] == b"PK"


def test_relay_consent_and_scoped_summary(site, monkeypatch):
    client, body, _ = site
    monkeypatch.setattr(provider_module, "_RELAY_HOSTS", ("relay.example.invalid",))
    monkeypatch.setenv("LLM_API_URL", "https://relay.example.invalid/v1/chat/completions")
    monkeypatch.setenv("UD_LLM_MODEL", "gemini-4-neon")
    with patch.object(RelayProvider, "_session", return_value=(2, "dummy-session")), patch("http.client.HTTPSConnection") as https:
        body["site_data"] = survey()
        assert client.post(PREFIX + "/runs", json=body).status_code == 422
        https.assert_not_called()
        uri, _ = create(client, {**body, "public_data_confirmed": True, "allow_remote_summary": True})
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "0.0035"
        response.read.return_value = json.dumps({"choices": [{"message": {
            "content": json.dumps(propose("s1", "f2", "f3", "f1"))}, "finish_reason": "stop"}]}).encode()
        preview = client.post(uri + "/preview", json={})
        assert preview.status_code == 200, preview.text
        assert preview.json()["status"] == "ok", preview.text
        assert preview.json()["provider_usage"][0]["charged_yuan"] == "0.0035"
        assert all(json.dumps(v) not in conn.request.call_args.args[2].decode() for v in (
            "gate_a", "gate_b", "corridor_1", PID, "private-survey-reference", "private-planning-target"))
        assert "104.087" not in conn.request.call_args.args[2].decode() and "30.67" not in conn.request.call_args.args[2].decode()
        assert client.post(uri + "/preview", json={}).json() == preview.json()
        assert conn.request.call_count == 1


def test_lookup_then_timeout_is_not_a_valid_preview(site, monkeypatch):
    client, body, _ = site
    local(monkeypatch)
    uri, run = create(client, {**body, "site_data": survey()})
    lookup = {"schema_version": "planning.request.v1", "intent": "request_evidence", "scope_ref": run["scope_ref"],
              "feature_refs": ["gate_a"], "evidence_kind": "gate_access", "purpose": "walk_variant"}
    with patch.object(ConfiguredProvider, "complete", side_effect=[(json.dumps(lookup), None), TimeoutError()]) as request:
        res = client.post(uri + "/preview", json={})
        assert res.status_code == 200
        preview = res.json()
        assert preview["status"] == "blocked" and preview["reason_code"] == "PROVIDER_UNAVAILABLE", preview
        assert not preview.get("artifact_ref") and "facts" not in preview
        assert preview["request_count"] == request.call_count == 2


def test_timeout_retains_reason_and_usage(site, monkeypatch):
    client, body, _ = site
    local(monkeypatch)
    uri, run = create(client, body)
    with patch.object(ConfiguredProvider, "_post", side_effect=TimeoutError()):
        preview = client.post(uri + "/preview", json={}).json()
        assert preview["status"] == "blocked" and preview["reason_code"] == "PROVIDER_UNAVAILABLE", preview
        assert preview["request_count"] == 1 and len(preview["provider_usage"]) == 1


def test_local_brief_validation_returns_actionable_error(site, monkeypatch):
    client, body, _ = site
    local(monkeypatch)
    uri, _ = create(client, {**body, "brief": {"goal": "Open A/B passage"}})
    with patch.object(ConfiguredProvider, "_post") as post:
        res = client.post(uri + "/preview", json={})
        assert res.status_code == 200 and res.json()["status"] == "blocked", res.text
        assert res.json()["reason_code"] == "INVALID_BRIEF" and res.json()["request_count"] == 0
        post.assert_not_called()


@pytest.mark.parametrize(("status", "code"), [(401, "RELAY_LOGIN_REQUIRED"), (402, "RELAY_BALANCE_LOW"), (500, "RELAY_UNAVAILABLE")])
def test_relay_error_is_not_retried_or_masked(site, monkeypatch, status, code):
    client, body, _ = site
    monkeypatch.setattr(provider_module, "_RELAY_HOSTS", ("relay.example.invalid",))
    monkeypatch.setenv("LLM_API_URL", "https://relay.example.invalid/v1/chat/completions")
    monkeypatch.setenv("UD_LLM_MODEL", "gemini-4-neon")
    with patch.object(RelayProvider, "_session", return_value=(2, "dummy-session")), patch("http.client.HTTPSConnection") as https:
        uri, _ = create(client, {**body, "public_data_confirmed": True, "allow_remote_summary": True})
        conn = https.return_value
        conn.getresponse.return_value.status = status
        preview = client.post(uri + "/preview", json={}).json()
        assert preview["reason_code"] == code and preview["status"] == "blocked", preview
        assert preview["request_count"] == conn.request.call_count == 1
        assert preview["provider_usage"][0]["charged_yuan"] is None and not preview["artifact_ref"]


def test_deepseek_consent_and_scoped_summary(site, monkeypatch):
    client, body, _ = site
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-deepseek-key-123456")
    skills = client.get(PREFIX + "/skills").json()
    assert skills["configured_model_available"] is True
    assert skills["configured_model_kind"] == "deepseek"
    assert skills["configured_model_name"] == "deepseek-chat"
    assert skills["requires_remote_consent"] is True
    with patch("http.client.HTTPSConnection") as https:
        body["site_data"] = survey()
        assert client.post(PREFIX + "/runs", json=body).status_code == 422
        https.assert_not_called()
        uri, _ = create(client, {**body, "provider_kind": "deepseek", "public_data_confirmed": True,
                                 "allow_remote_summary": True})
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 210, "completion_tokens": 55, "total_tokens": 265,
                      "prompt_cache_hit_tokens": 128, "prompt_cache_miss_tokens": 82},
            "choices": [{"message": {"content": json.dumps(propose("s1", "f2", "f3", "f1"))},
                         "finish_reason": "stop"}],
        }).encode()
        preview = client.post(uri + "/preview", json={})
        assert preview.status_code == 200, preview.text
        data = preview.json()
        assert data["status"] == "ok", data
        assert data["provider_usage"][0]["usage"]["input_tokens"] == 210
        assert data["provider_usage"][0]["usage"]["cache_read_tokens"] == 128
        assert data["provider_usage"][0]["charged_yuan"] is None
        wire_text = conn.request.call_args.args[2].decode()
        user_msg = json.loads(wire_text)["messages"][1]["content"]
        for forbidden in (
            "gate_a", "gate_b", "corridor_1", PID, "private-survey-reference", "private-planning-target",
            "sk-test-deepseek-key-123456",
        ):
            assert json.dumps(forbidden) not in wire_text, f"Leaked {forbidden!r}"
            assert json.dumps(forbidden) not in user_msg, f"Leaked {forbidden!r} in user prompt"
        assert "104.087" not in wire_text and "30.67" not in wire_text
        assert conn.request.call_count == 1
