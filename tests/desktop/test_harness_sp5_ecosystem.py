"""Offline tests for SP5: S5 bidirectional negotiation matrix, teacher course templates, student audit, and read-only MCP."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import duckdb
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from desktop.backend import materials_parser as mp, project_materials as pm
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_s5.course_templates import (
    CourseTemplateStore,
    build_default_course_template,
    build_student_submission_audit,
    export_course_template,
    parse_course_template,
)
from desktop.backend.harness_s5.negotiation import (
    NegotiationStore,
    evaluate_negotiation_round,
    mediate_negotiation_with_deepseek,
)
from desktop.backend.harness_s5.readonly_mcp import ReadOnlyHarnessMCPServer
from desktop.backend.harness_sp1.store import ProposalTreeStore
from desktop.backend.routers import harness_s5 as s5_api
from src.core import runtime_adapter, spatial_engine_v2 as spatial

PID = "sp5_eco_site"
ROOT = Path(__file__).resolve().parents[2]


def test_s5_bidirectional_matrix_detects_conflicts_and_addresses_demands(tmp_path):
    store = NegotiationStore(tmp_path, PID)
    d1 = store.add_demand(
        stakeholder_group="heritage_expert", stakeholder_label="文保专家",
        target_stable_uid="bldg_01", priority="must", intent="preserve",
        summary="历史院落建筑必须保留修缮，禁止拆除。",
    )
    d2 = store.add_demand(
        stakeholder_group="resident", stakeholder_label="片区居民",
        target_stable_uid="gate_02", priority="high", intent="open_access",
        summary="希望打开北侧封闭出入口并增加步行连通。",
    )
    d3 = store.add_demand(
        stakeholder_group="merchant", stakeholder_label="沿街商户",
        target_stable_uid="plot_03", priority="normal", intent="business_vitality",
        summary="底层希望增加活力商业界面。",
    )
    demands = store.list_demands()
    res = evaluate_negotiation_round(
        demands,
        variant_a_actions=[
            {"action_ref": "a1", "target_stable_uid": "bldg_01", "op": "discuss_removal", "summary": "拆除讨论"},
            {"action_ref": "a2", "target_stable_uid": "gate_02", "op": "open_gate", "summary": "开放北门"},
        ],
        variant_b_actions=[
            {"action_ref": "b1", "target_stable_uid": "bldg_01", "op": "repair", "summary": "修缮活化"},
            {"action_ref": "b2", "target_stable_uid": "gate_02", "op": "open_gate", "summary": "开放北门"},
            {"action_ref": "b3", "target_stable_uid": "plot_03", "op": "ground_floor_retail", "summary": "底层商业激活"},
        ],
    )
    assert res["variant_a"]["status"] == "blocked"
    assert res["variant_a"]["summary"]["must_conflict_count"] == 1
    assert res["variant_a"]["summary"]["unaddressed_count"] == 1
    assert res["variant_b"]["status"] == "ok"
    assert res["variant_b"]["summary"]["satisfaction_rate_pct"] == 100.0
    # Bidirectional check: action b1 points back to demand d1
    b1_row = next(a for a in res["variant_b"]["action_to_demands"] if a["action_ref"] == "b1")
    assert d1["demand_id"] in b1_row["addresses_demand_ids"]
    a1_row = next(a for a in res["variant_a"]["action_to_demands"] if a["action_ref"] == "a1")
    assert d1["demand_id"] in a1_row["conflicts_demand_ids"]
    assert d2["demand_id"] and d3["demand_id"]


def test_s5_deepseek_mediation_filters_fabricated_ids_and_numbers(tmp_path, monkeypatch):
    store = NegotiationStore(tmp_path, PID)
    d1 = store.add_demand(
        stakeholder_group="resident", stakeholder_label="居民",
        target_stable_uid="bldg_01", priority="must", intent="preserve", summary="保留建筑",
    )
    rr = evaluate_negotiation_round(
        store.list_demands(),
        [{"action_ref": "act_real", "target_stable_uid": "bldg_01", "op": "repair"}],
        [{"action_ref": "act_real", "target_stable_uid": "bldg_01", "op": "discuss_removal"}],
    )
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-s5-key")
    with patch("http.client.HTTPSConnection") as https:
        resp = https.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 180, "completion_tokens": 60, "total_tokens": 240},
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "summary": "建议优先采纳修缮方案并避免触发保护对象冲突，与居民保持沟通。",
                        "cited_demand_ids": ["dem_1", "dem_999"],
                        "cited_clause_ids": ["act_1", "act_fake"],
                    })
                }
            }],
        }).encode("utf-8")
        out = mediate_negotiation_with_deepseek(rr, opt_in=True, public_data=True)
        assert out["cited_demand_ids"] == [d1["demand_id"]]
        assert out["cited_action_refs"] == ["act_real"]
        assert out["audit"]["post_filter_hallucination_rate"] == 0.0


def test_teacher_course_template_yaml_json_roundtrip_and_student_audit(tmp_path):
    tpl = build_default_course_template("2026 历史街区更新课程")
    tpl["allowed_ai_modes"] = ["manual_only"]
    yml = export_course_template(tpl, fmt="yaml")
    parsed_y = parse_course_template(yml, fmt="yaml")
    assert parsed_y["course_title"] == "2026 历史街区更新课程"
    jsn = export_course_template(parsed_y, fmt="json")
    parsed_j = parse_course_template(jsn, fmt="json")
    assert parsed_j == parsed_y

    CourseTemplateStore(tmp_path, PID).save_template(parsed_j)
    # Register 1 human node + 1 ai_edited node -> manual_only policy violation flagged honestly!
    tree = ProposalTreeStore(tmp_path, PID)
    tree.register_node(skill_id="renewal_variants", run_ref="r0_1", title="手工方案", snapshot_digest="a" * 32, origin="human")
    tree.register_node(skill_id="massing_study", run_ref="s4_1", title="AI辅助体块", snapshot_digest="b" * 32, origin="ai_edited")

    audit = build_student_submission_audit(tmp_path, PID)
    assert audit["attribution"]["human_count"] == 1
    assert audit["attribution"]["ai_edited_count"] == 1
    assert audit["attribution"]["human_pct"] == 50.0
    assert audit["attribution"]["ai_edited_pct"] == 50.0
    assert audit["policy_compliant"] is False
    assert any("manual_only" in v for v in audit["policy_violations"])
    assert len(audit["decision_audit_chain"]) == 2


def test_readonly_mcp_stdio_subprocess_allows_4_readonly_tools_and_denies_writes_and_cross_project(tmp_path):
    pdir = tmp_path / PID
    pdir.mkdir(parents=True)
    # Seed workspace.duckdb
    ws_path = pdir / "workspace.duckdb"
    with duckdb.connect(str(ws_path)) as db:
        db.execute("CREATE TABLE boundary AS SELECT 1 AS id, 'scope' AS name;")
        db.execute("CREATE TABLE road_syntax_v2 AS SELECT 1 AS road_id, 8.5 AS int_r800;")
        db.execute("CREATE TABLE gvi AS SELECT 1 AS point_id, 14.5 AS gvi;")
        db.execute("CREATE TABLE fused_plots AS SELECT 101 AS plot_id, 72.0 AS mpi_score;")
        db.execute("CHECKPOINT")
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()

    # Seed project-materials.duckdb
    raw_doc = b"local-pdf-blob-secret-bytes"
    digest_hex = sha256(raw_doc).hexdigest()
    mat_id = "3" * 32
    blocks = [mp.Block(number=1, text="保护要求：历史街区建筑高度严格控制在18米以内。")]
    item = pm.Material(
        id=mat_id, name="风貌保护规划.pdf", kind="pdf", size_bytes=len(raw_doc), sha256=digest_hex,
        parse_status="parsed", total_units=1, processed_units=1, text_units=1, image_units=0, failed_units=0,
        character_count=len(blocks[0].text), truncated=False,
    )
    with duckdb.connect(str(pdir / pm.DB)) as mdb:
        mdb.execute("CREATE TABLE materials(owner VARCHAR NOT NULL, id VARCHAR PRIMARY KEY, digest VARCHAR NOT NULL UNIQUE, metadata VARCHAR NOT NULL, blocks VARCHAR NOT NULL, original BLOB NOT NULL, created TIMESTAMPTZ NOT NULL DEFAULT current_timestamp)")
        mdb.execute("INSERT INTO materials(owner,id,digest,metadata,blocks,original) VALUES (?,?,?,?,?,?)", [PID, mat_id, digest_hex, item.model_dump_json(), pm._TEXT.dump_json(blocks).decode("utf-8"), raw_doc])

    ProposalTreeStore(pdir, PID).register_node(skill_id="negotiation", run_ref="neg_1", title="第一轮协商", snapshot_digest="d" * 32)

    # Real stdio subprocess MCP test!
    rpc_batch = "\n".join(json.dumps(r) for r in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_authorized_project_meta", "arguments": {"project_id": PID}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_diagnosis_summary", "arguments": {"project_id": PID}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_adopted_proposals", "arguments": {"project_id": PID}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "search_project_materials_summary", "arguments": {"project_id": PID, "query": "18米"}}},
        # Privilege escalation / write attempts MUST be denied!
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "execute_sql", "arguments": {"sql": "DROP TABLE boundary"}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "write_file", "arguments": {"path": "x", "content": "y"}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "desktop_click", "arguments": {"x": 10, "y": 10}}},
        # Cross-project scope escalation MUST be denied!
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "get_authorized_project_meta", "arguments": {"project_id": "other_secret_project"}}},
        # Unknown tool argument MUST be denied (-32602 additionalProperties: false)
        {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "get_authorized_project_meta", "arguments": {"project_id": PID, "extra_injected": True}}},
    ]) + "\n"

    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "harness_mcp_readonly.py"), "--project-dir", str(pdir), "--project-id", PID],
        input=rpc_batch,
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    replies = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.strip().splitlines())}
    assert replies[1]["result"]["readOnly"] is True
    assert len(replies[2]["result"]["tools"]) == 4
    assert replies[3]["result"]["structuredContent"]["boundary_feature_count"] == 1
    assert replies[4]["result"]["structuredContent"]["mean_gvi_pct"] == 14.5
    assert len(replies[5]["result"]["structuredContent"]["tree_nodes"]) == 1
    mat_sc = replies[6]["result"]["structuredContent"]
    assert len(mat_sc["hits"]) == 1
    # Disconnected project material text MUST be redacted (never leaked to external MCP clients!)
    assert mat_sc["hits"][0]["excerpt"] is None and mat_sc["hits"][0]["excerpt_redacted"] is True
    assert "local-pdf-blob" not in json.dumps(replies[6])
    # All 3 write/desktop tools strictly refused (-32601)
    for bad_id in (7, 8, 9):
        assert replies[bad_id]["error"]["code"] == -32601
        assert "PERMISSION_DENIED_READONLY_MCP" in replies[bad_id]["error"]["message"]
    # Cross-project strictly refused (-32003)
    assert replies[10]["error"]["code"] == -32003
    assert "UNAUTHORIZED_PROJECT_SCOPE" in replies[10]["error"]["message"]
    # Unknown extra argument strictly refused (-32602)
    assert replies[11]["error"]["code"] == -32602
    # workspace.duckdb untouched!
    assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before


def test_sp5_http_endpoints_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    engine._project_dir(PID)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)

    app = FastAPI()
    app.include_router(s5_api.router)
    with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
        d = client.post("/api/v1/harness-s5/demands", json={
            "project_id": PID, "stakeholder_group": "resident", "stakeholder_label": "社区代表",
            "target_stable_uid": "gate_01", "priority": "must", "intent": "open_access", "summary": "开放通道",
        })
        assert d.status_code == 200, d.text
        ev = client.post("/api/v1/harness-s5/negotiation/evaluate", json={
            "project_id": PID, "title": "首轮协商",
            "variant_a_actions": [{"action_ref": "a1", "target_stable_uid": "gate_01", "op": "close_gate"}],
            "variant_b_actions": [{"action_ref": "b1", "target_stable_uid": "gate_01", "op": "open_gate"}],
        })
        assert ev.status_code == 200 and ev.json()["variant_b"]["summary"]["satisfaction_rate_pct"] == 100.0

        tpl = client.get("/api/v1/harness-s5/course-template", params={"project_id": PID, "fmt": "yaml"})
        assert tpl.status_code == 200
        imp = client.post("/api/v1/harness-s5/course-template/import", json={
            "project_id": PID, "format": "yaml", "content": tpl.json()["serialized"],
        })
        assert imp.status_code == 200

        aud = client.get("/api/v1/harness-s5/student-audit", params={"project_id": PID})
        assert aud.status_code == 200 and aud.json()["attribution"]["total_actions"] >= 1

        rpc_deny = client.post("/api/v1/harness-s5/mcp/rpc", json={
            "project_id": PID,
            "rpc": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "delete_workspace", "arguments": {}}},
        })
        assert rpc_deny.status_code == 200 and rpc_deny.json()["error"]["code"] == -32601
