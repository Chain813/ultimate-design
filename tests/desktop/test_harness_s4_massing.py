"""Offline tests for SP3 S4 parametric massing, regulatory checks, bounded repair, zero-coord AI, and white-model preview."""
from __future__ import annotations

from hashlib import sha256
import json
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_s4.engine import (
    MAX_REPAIR_ROUNDS,
    evaluate_massing_variant,
    propose_massing_params_with_deepseek,
    repair_massing_variant,
    sanitize_massing_params,
)
from desktop.backend.harness_sp1.store import ProposalTreeStore
from desktop.backend.routers import harness_s4 as s4_api
from src.core import runtime_adapter, spatial_engine_v2 as spatial

PID = "sp3_s4_site"
PARCEL_RECT = {
    "type": "Polygon",
    "coordinates": [[
        [104.0820, 30.6690],
        [104.0832, 30.6690],
        [104.0832, 30.6699],
        [104.0820, 30.6699],
        [104.0820, 30.6690],
    ]],
}
PROTECTED_HERITAGE = {
    "type": "Polygon",
    "coordinates": [[
        [104.0829, 30.66965],
        [104.08312, 30.66965],
        [104.08312, 30.66985],
        [104.0829, 30.66985],
        [104.0829, 30.66965],
    ]],
}


def test_all_four_layouts_stay_inside_setback_and_avoid_protected_locks():
    cond = {"max_far": 3.0, "max_density_pct": 45.0, "min_green_ratio_pct": 25.0, "max_height_m": 40.0, "min_setback_m": 6.0}
    for layout in ("courtyard", "row_bars", "point_towers", "podium_tower"):
        res = evaluate_massing_variant(
            PARCEL_RECT,
            {
                "layout_type": layout,
                "orientation_deg": 10.0,
                "setback_m": 6.5,
                "podium_floors": 2,
                "main_floors": 4,
                "stepped_high_floors": 6,
                "floor_height_m": 3.5,
                "coverage_target_pct": 30.0,
                "green_open_ratio_pct": 35.0,
            },
            cond,
            protected_geoms=[PROTECTED_HERITAGE],
        )
        assert res["status"] == "ok", f"{layout}: {res['violations']}"
        assert res["metrics"]["protected_conflict_count"] == 0
        assert res["metrics"]["actual_min_setback_m"] >= 6.0
        assert res["metrics"]["volume_count"] >= 1
        # Missing demolition denominator stays None / insufficient_data (NEVER 0!)
        assert res["metrics"]["demolition_ratio_pct"] is None
        assert res["metrics"]["demolition_status"] == "insufficient_data"


def test_height_setback_far_density_breaches_block_and_bounded_repair_converges_within_2_rounds():
    cond = {
        "max_far": 1.6,
        "max_density_pct": 32.0,
        "min_green_ratio_pct": 35.0,
        "max_height_m": 24.0,
        "min_setback_m": 8.0,
    }
    bad_params = {
        "layout_type": "podium_tower",
        "orientation_deg": 0.0,
        "setback_m": 2.0,          # breaches min_setback_m=8
        "podium_floors": 3,
        "main_floors": 8,
        "stepped_high_floors": 12, # 43.2m breaches max_height_m=24
        "floor_height_m": 3.6,
        "coverage_target_pct": 55.0,  # breaches density & green & FAR
        "green_open_ratio_pct": 20.0,
    }
    raw = evaluate_massing_variant(PARCEL_RECT, bad_params, cond)
    assert raw["status"] == "blocked"
    v_ids = {v["rule_id"] for v in raw["violations"]}
    assert {"R_PLAN_HEIGHT", "R_PLAN_SETBACK", "R_PLAN_FAR", "R_PLAN_DENSITY", "R_PLAN_GREEN"} <= v_ids

    repaired = repair_massing_variant(PARCEL_RECT, bad_params, cond, max_rounds=MAX_REPAIR_ROUNDS)
    assert repaired["status"] == "ok", repaired["violations"]
    assert 1 <= repaired["repair_rounds_used"] <= MAX_REPAIR_ROUNDS
    assert repaired["metrics"]["max_height_m"] <= 24.0
    assert repaired["metrics"]["actual_min_setback_m"] >= 8.0
    assert repaired["metrics"]["far"] <= 1.6
    assert repaired["metrics"]["building_density_pct"] <= 32.0
    assert repaired["metrics"]["green_ratio_pct"] >= 35.0


def test_impossible_constraints_stay_blocked_without_oscillation():
    # Impossible: demolition ratio 30% > 20% redline + min_far > max_far
    cond = {
        "max_far": 1.0,
        "min_far": 2.5,
        "max_height_m": 12.0,
        "assumed_demolish_parcel_existing": True,
        "existing_parcel_gfa_m2": 3000.0,
        "site_total_existing_gfa_m2": 10000.0,
        "max_demolition_ratio_pct": 20.0,
    }
    res = repair_massing_variant(
        PARCEL_RECT,
        {"layout_type": "row_bars", "setback_m": 5.0, "main_floors": 3, "stepped_high_floors": 3},
        cond,
        max_rounds=2,
    )
    assert res["status"] == "blocked"
    assert res["repair_rounds_used"] <= 2
    assert res["metrics"]["demolition_ratio_pct"] == 30.0
    assert any(v["rule_id"] == "R_RENEWAL_DEMO_20" for v in res["violations"])


def test_model_coordinate_fields_are_strictly_rejected():
    with pytest.raises(ContractError, match="COORDINATES_FORBIDDEN_IN_MASSING_PARAMS"):
        sanitize_massing_params({
            "layout_type": "courtyard",
            "setback_m": 6.0,
            "coordinates": [[[104.08, 30.66]]],
        })


def test_deepseek_propose_enforces_consent_and_zero_coordinates(monkeypatch):
    with pytest.raises(ContractError, match="OUTBOUND_CONSENT_REQUIRED"):
        propose_massing_params_with_deepseek(PARCEL_RECT, {"max_height_m": 24.0}, opt_in=False, public_data=True)

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-dummy-sp3-s4-test-0001")
    with patch("http.client.HTTPSConnection") as https:
        resp = https.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 210, "completion_tokens": 140, "total_tokens": 350},
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "variant_a": {
                            "layout_type": "courtyard",
                            "orientation_deg": 0,
                            "setback_m": 6.0,
                            "podium_floors": 0,
                            "main_floors": 4,
                            "stepped_high_floors": 5,
                            "floor_height_m": 3.6,
                            "coverage_target_pct": 28.0,
                            "green_open_ratio_pct": 36.0,
                            "program_mix": {"residential_pct": 50, "commercial_pct": 30, "public_service_pct": 20},
                            "rationale": "围合院落组织公共绿院。",
                        },
                        "variant_b": {
                            "layout_type": "point_towers",
                            "orientation_deg": 15,
                            "setback_m": 6.0,
                            "podium_floors": 0,
                            "main_floors": 5,
                            "stepped_high_floors": 6,
                            "floor_height_m": 3.6,
                            "coverage_target_pct": 24.0,
                            "green_open_ratio_pct": 42.0,
                            "program_mix": {"residential_pct": 60, "commercial_pct": 20, "public_service_pct": 20},
                            "rationale": "点式布局打通南北通风廊道。",
                        },
                    }),
                },
            }],
        }).encode("utf-8")
        out = propose_massing_params_with_deepseek(PARCEL_RECT, {"max_height_m": 24.0}, opt_in=True, public_data=True)
        assert out["zero_coordinates_verified"] is True
        assert out["variant_a_params"]["layout_type"] == "courtyard"
        assert out["variant_b_params"]["layout_type"] == "point_towers"
        # Ensure wire payload sent to DeepSeek contained NO parcel coordinates
        sent_bytes = https.return_value.request.call_args[0][2]
        assert b"104.082" not in sent_bytes and b"30.669" not in sent_bytes


@pytest.fixture
def s4_client(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "sp3-test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    folder = engine._project_dir(PID)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)

    db = engine._get_connection(PID)
    db.execute("""
        CREATE TABLE boundary AS
            SELECT 1 AS id, 'scope' AS name, ST_MakeEnvelope(104.080, 30.667, 104.086, 30.672) AS geom;
        CREATE TABLE fused_plots AS
            SELECT 101 AS plot_id, '核心商住地块' AS name, 24.0 AS height_limit_m, 6.0 AS setback_m,
                   2.0 AS target_far, 0.35 AS target_bcr,
                   ST_MakeEnvelope(104.0820, 30.6690, 104.0832, 30.6699) AS geom;
        CREATE TABLE buildings AS
            SELECT 1 AS bldg_id, 2 AS floor, 8.0 AS height_m, TRUE AS is_historical, 'normal' AS prop_style,
                   104.0829 AS min_lon, 30.66965 AS min_lat, 104.08312 AS max_lon, 30.66985 AS max_lat,
                   200.0 AS footprint_m2,
                   ST_MakeEnvelope(104.0829, 30.66965, 104.08312, 30.66985) AS geom;
        CREATE TABLE roads AS
            SELECT 1 AS road_id, '主街' AS name,
                   104.081 AS min_lon, 30.6685 AS min_lat, 104.085 AS max_lon, 30.6685 AS max_lat,
                   ST_GeomFromText('LINESTRING(104.081 30.6685, 104.085 30.6685)') AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR);
    """)
    db.execute("CHECKPOINT")
    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)

    app = FastAPI()
    app.include_router(s4_api.router)
    try:
        with TestClient(app, headers={"X-UD-Token": "sp3-test-token"}) as client:
            yield client, folder, engine, ws_path, ws_sha_before
    finally:
        c = engine._connections.pop(PID, None)
        if c is not None:
            c.close()


def test_sp3_http_evaluate_repair_white_model_save_and_workspace_immutable(s4_client):
    client, folder, engine, ws_path, ws_sha_before = s4_client

    # 1. List parcels + protected locks
    p_res = client.get("/api/v1/harness-s4/parcels", params={"project_id": PID})
    assert p_res.status_code == 200, p_res.text
    pdata = p_res.json()
    assert len(pdata["parcels"]) == 1
    assert pdata["parcels"][0]["parcel_ref"] == "plot_101"
    assert pdata["protected_lock_count"] == 1

    # 2. Evaluate with auto_repair=True (mock rag_engine to keep offline test fast & zero-network)
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[(0.9, "控规限高与容积率条款", "GB50180")]):
        ev = client.post("/api/v1/harness-s4/evaluate", json={
            "project_id": PID,
            "parcel_ref": "plot_101",
            "conditions": {"max_far": 2.0, "max_density_pct": 35.0, "min_green_ratio_pct": 30.0, "max_height_m": 24.0, "min_setback_m": 6.0},
            "variant_a": {
                "layout_type": "courtyard", "orientation_deg": 0, "setback_m": 2.0,
                "podium_floors": 0, "main_floors": 8, "stepped_high_floors": 10,
                "floor_height_m": 3.6, "coverage_target_pct": 50.0, "green_open_ratio_pct": 25.0,
            },
            "auto_repair": True,
            "max_repair_rounds": 2,
        })
    assert ev.status_code == 200, ev.text
    comp = ev.json()
    assert comp["variant_a"]["status"] == "ok"
    assert comp["variant_a"]["repair_rounds_used"] >= 1
    assert comp["variant_b"]["status"] == "ok"

    # 3. Render 2.5D architectural white-model PNG preview
    wm = client.post("/api/v1/harness-s4/white-model-preview", json={
        "project_id": PID,
        "parcel_ref": "plot_101",
        "massing_fc": comp["variant_a"]["features"],
        "mode": "white_model",
        "view_preset": "birdseye_sw",
        "width": 640,
        "height": 440,
    })
    assert wm.status_code == 200, wm.text
    assert wm.headers["content-type"].startswith("image/png")
    assert wm.content[:8] == b"\x89PNG\r\n\x1a\n" and len(wm.content) > 4000

    # 4. Save study -> persists to harness-proposals.duckdb & registers in proposal_tree_nodes
    sv = client.post("/api/v1/harness-s4/save", json={
        "project_id": PID,
        "parcel_ref": "plot_101",
        "parcel_name": "核心商住地块",
        "origin": "human",
        "selected_variant": "A",
        "conditions": comp["conditions"],
        "comparison": comp,
        "register_tree": True,
    })
    assert sv.status_code == 200, sv.text
    sv_data = sv.json()
    assert sv_data["study_id"].startswith("s4_")
    assert sv_data["tree_node_id"] is not None

    nodes = ProposalTreeStore(folder, PID).list_nodes()
    assert len(nodes) == 1 and nodes[0]["skill_id"] == "massing_study"

    # 5. Confirm workspace.duckdb untouched
    c = engine._connections.pop(PID, None)
    if c is not None:
        c.close()
    assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
