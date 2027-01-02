"""Offline integration tests for Backend Track 3 (0->1 Workflow Graph, Platform Packs, SSE UI Actions).

Covers:
  - `workflow_graph`: 7-milestone DAG (`M0_PROJECT`..`M6_AIGC_DELIVERY`), `compute_project_readiness`,
    `check_milestones`, and token-bounded `build_workspace_state_snapshot` (<= 1,200 tokens).
  - `GET /api/v1/system/project-readiness`: live readiness, redline status (`missing` | `preset_seed`
    | `verified_explicit`), counts, and actionable blockers.
  - `ToolRisk = "workspace_write"` guard matrix: `ask` in `balanced`, `deny` in `read_only`,
    `approve` in `auto_sandbox` (while `paid_media` ALWAYS triggers `ask`).
  - `ToolExecutionPipeline.execute`: structured `PREREQUISITE_UNMET` interception when
    `requires_milestones` is unmet, emitting `missing_milestone`, `can_auto_resolve_tools`,
    `ui_actions`, and `interactive_card` (never a raw dead-end string).
  - Platform packs (`pack_workspace_bootstrap`, `pack_data_acquisition`, `pack_core_workflow_stages`,
    `pack_ui_navigation`, `pack_aigc_studio`): `verify_tool_catalog()["ok"] is True`, default loading
    of `pack_workspace_bootstrap` + `pack_ui_navigation` in `general` mode (<= 36 visible tools),
    `propose_ui_action`, `query_statutory_rag`, `geocode_place_and_propose_redline`, and
    `confirm_preset_redline` upgrading `preset_seed` -> `explicit_import`.
  - Preset redline unblocking (`harness_r0/scope.py`, `harness_sp2/s2_quantitative.py`) with
    `preset_boundary_warning=True` while still rejecting missing/unverified boundaries.
  - `ui_context` Pydantic validation (`UiContextBody`, rejecting extra keys with 422), per-turn
    `<workspace_state_snapshot>` injection, and named `ui_action` + `interactive_card` SSE events
    in `/api/v1/harness-core/agent/sessions/{id}/turn/stream`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from desktop.backend import main as backend_main
from desktop.backend.harness_core.agent_loop import AutonomousAgentRuntime
from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import ToolExecutionPipeline
from desktop.backend.harness_core.tool_registry import (
    MAX_ACTIVE_TURN_TOOLS,
    AgentToolRegistry,
    ToolContext,
    verify_tool_catalog,
)
from desktop.backend.harness_core.workflow_graph import (
    MILESTONE_ORDER,
    build_workspace_state_snapshot,
    check_milestones,
    compute_project_readiness,
)
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_sp2.s2_quantitative import run_quantitative_diagnosis
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "platform_integ_site"


def _parse_sse_frames(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    cur_event = "message"
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            cur_event = "message"
            continue
        if s.startswith("event:"):
            cur_event = s[6:].strip()
        elif s.startswith("data:"):
            data_str = s[5:].strip()
            if data_str == "[DONE]":
                break
            frames.append((cur_event, json.loads(data_str)))
    return frames


def _seed_empty_project(tmp_path: Path, monkeypatch, pid: str = PID):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-tok")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", pid)
    monkeypatch.setattr(
        backend_main,
        "_warmup_spatial_engine_bg",
        lambda: backend_main._spatial_warmup_done.set(),
    )

    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(pid, name="平台集成测试空白工程", city="长春市", clone_default=False)
    engine.switch_project(pid)
    engine.ensure_project_initialized(pid)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    folder = engine._project_dir(pid)
    return engine, folder


def _close_engine(engine: spatial_v2.SpatialEngineV2, pid: str = PID) -> None:
    conn = engine._connections.pop(pid, None)
    if conn is not None:
        conn.close()


def _tc_reply(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    raw_args = json.dumps(args, ensure_ascii=False)
    return {
        "call_id": f"llm_{call_id}",
        "trace_id": "tr_platform_test",
        "provider": "gemini_direct",
        "model": "gemini-helium",
        "content": "",
        "tool_calls": [{"id": call_id, "name": name, "arguments_dict": args, "raw_arguments": raw_args}],
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 180, "output_tokens": 40, "cache_read_tokens": 0, "total_tokens": 220},
        "estimated_cost_cny": 0.0002,
        "latency_ms": 20,
        "raw_message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": raw_args}}],
        },
        "images_stripped": 0,
    }


def _final_reply(content: str) -> dict[str, Any]:
    return {
        "call_id": "llm_final",
        "trace_id": "tr_platform_test",
        "provider": "gemini_direct",
        "model": "gemini-helium",
        "content": content,
        "tool_calls": [],
        "finish_reason": "stop",
        "usage": {"input_tokens": 200, "output_tokens": 50, "cache_read_tokens": 0, "total_tokens": 250},
        "estimated_cost_cny": 0.0002,
        "latency_ms": 20,
        "raw_message": {"role": "assistant", "content": content},
        "images_stripped": 0,
    }


# ── 1. Workflow Graph Readiness & Live Snapshot ──────────────────────────────


def test_workflow_graph_readiness_progression_and_snapshot_budget(tmp_path, monkeypatch):
    engine, folder = _seed_empty_project(tmp_path, monkeypatch)
    try:
        # Stage A: blank project -> redline missing, current_milestone = M1_REDLINE_VERIFIED
        r0 = compute_project_readiness(PID, engine=engine, project_dir=folder)
        assert r0["project_id"] == PID
        assert r0["redline_status"] == "missing"
        assert r0["current_milestone"] == "M1_REDLINE_VERIFIED"
        assert [m["id"] for m in r0["milestones"]] == list(MILESTONE_ORDER)
        assert r0["milestones"][0]["status"] == "ready"
        assert r0["milestones"][1]["status"] == "current"
        assert r0["milestones"][2]["status"] == "locked"
        assert r0["counts"] == {"plots": 0, "buildings": 0, "roads": 0, "poi": 0, "materials": 0}
        assert len(r0["blockers"]) >= 1
        assert r0["blockers"][0]["missing_milestone"] == "M1_REDLINE_VERIFIED"
        assert any(a["kind"] == "open_redline_drawer" for a in r0["blockers"][0]["actions"])

        # check_milestones returns structured PREREQUISITE_UNMET remediation
        chk = check_milestones(("M1_REDLINE_VERIFIED",), r0)
        assert chk["ok"] is False
        assert chk["reason_code"] == "PREREQUISITE_UNMET"
        assert chk["missing_milestone"] == "M1_REDLINE_VERIFIED"
        assert "geocode_place_and_propose_redline" in chk["can_auto_resolve_tools"]
        assert any(a["kind"] == "open_redline_drawer" for a in chk["ui_actions"])
        assert chk["interactive_card"]["card_type"] == "prerequisite_blocker"

        # Live workspace snapshot stays concise (<= 1,200 tokens) and includes ui_context
        snap = build_workspace_state_snapshot(
            PID,
            engine=engine,
            ui_context={"active_view": "site", "active_tab": "intake", "map_zoom": 14.5},
            project_dir=folder,
            readiness=r0,
        )
        assert "<workspace_state_snapshot>" in snap
        assert "</workspace_state_snapshot>" in snap
        assert "M1_REDLINE_VERIFIED" in snap
        assert "active_view=site" in snap
        assert (len(snap) // 3) <= 1200

        # Stage B: insert preset_seed boundary -> M1 ready, M2 current
        db = engine._get_connection(PID)
        db.execute(
            """
            INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
            VALUES (1, '教学预设范围', 500000.0, 104.080, 30.665, 104.090, 30.675,
                    ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675))
            """
        )
        rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
        db.execute(
            "INSERT OR REPLACE INTO stage_bus(stage_code, key, payload_json, updated_at) VALUES ('00', 'layer_source_boundary', ?, 1.0)",
            [json.dumps({"origin": "preset_seed", "count": 1, "revision": rev, "file": "preset.geojson"})],
        )
        r1 = compute_project_readiness(PID, engine=engine, project_dir=folder)
        assert r1["redline_status"] == "preset_seed"
        assert r1["current_milestone"] == "M2_BASE_GIS"
        assert check_milestones(("M1_REDLINE_VERIFIED",), r1)["ok"] is True

        # Stage C: confirm_preset_redline upgrades to verified_explicit + add roads & plots -> M2 ready, M3 current
        reg = build_default_registry(include_extensions=True, include_platform_packs=True)
        pipe = ToolExecutionPipeline(reg)
        ctx = ToolContext(project_id=PID, project_dir=folder, engine=engine, permission_preset="auto_sandbox")
        conf_res = pipe.execute("confirm_preset_redline", {}, ctx, call_id="c_confirm_preset")
        assert conf_res["status"] == "ok"
        assert conf_res["result"]["origin"] == "explicit_import"

        db.execute(
            """
            INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
            VALUES (1, 'r1', '主街', 'secondary', 2, 'urban_road', 300.0, 104.081, 30.670, 104.085, 30.670,
                    ST_GeomFromText('LINESTRING(104.081 30.670, 104.085 30.670)'));
            INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
            VALUES (101, '重点地块1', 10000.0, 104.082, 30.669, 104.084, 30.671,
                    ST_MakeEnvelope(104.082, 30.669, 104.084, 30.671));
            """
        )
        r2 = compute_project_readiness(PID, engine=engine, project_dir=folder)
        assert r2["redline_status"] == "verified_explicit"
        assert r2["current_milestone"] == "M3_DIAGNOSIS_LOCKED"
        assert r2["counts"]["roads"] == 1
        assert r2["counts"]["plots"] == 1
    finally:
        _close_engine(engine)


# ── 2. Platform Tool Packs, `workspace_write` Risk Guard & PREREQUISITE_UNMET ─


def test_platform_packs_workspace_write_guard_and_prerequisite_interception(tmp_path, monkeypatch):
    engine, folder = _seed_empty_project(tmp_path, monkeypatch)
    try:
        reg = build_default_registry(include_extensions=True, include_platform_packs=True)
        rep = verify_tool_catalog(reg)
        assert rep["ok"] is True, rep["issues"]
        assert rep["pack_count"] == 20
        assert rep["tool_count"] == 103

        # Default general mode loads pack_workspace_bootstrap & pack_ui_navigation within <= 36 cap
        agent_tools = AgentToolRegistry(reg, mode="general")
        vis = agent_tools.visible_names()
        assert len(vis) <= MAX_ACTIVE_TURN_TOOLS
        assert "pack_workspace_bootstrap" in agent_tools.loaded_packs()
        assert "pack_ui_navigation" in agent_tools.loaded_packs()
        assert "propose_ui_action" in vis
        assert "query_statutory_rag" in vis
        assert "get_workspace_readiness" in vis
        assert "confirm_preset_redline" in vis

        pipe = ToolExecutionPipeline(reg)

        # workspace_write risk guard matrix:
        # balanced -> ask | read_only -> deny | auto_sandbox -> approve
        # paid_media ALWAYS -> ask (even in auto_sandbox)
        ctx_bal = ToolContext(project_id=PID, project_dir=folder, engine=engine, permission_preset="balanced")
        ctx_ro = ToolContext(project_id=PID, project_dir=folder, engine=engine, permission_preset="read_only")
        ctx_sbx = ToolContext(project_id=PID, project_dir=folder, engine=engine, permission_preset="auto_sandbox")

        assert pipe.evaluate_guards("confirm_preset_redline", {}, ctx_bal)["decision"] == "ask"
        assert pipe.evaluate_guards("confirm_preset_redline", {}, ctx_ro)["decision"] == "deny"
        assert pipe.evaluate_guards("confirm_preset_redline", {}, ctx_sbx)["decision"] == "approve"
        assert pipe.evaluate_guards("generate_nano_banana_image", {"prompt": "test"}, ctx_sbx)["decision"] == "ask"
        assert pipe.evaluate_guards("generate_nano_banana_image", {"prompt": "test"}, ctx_ro)["decision"] == "deny"

        # PREREQUISITE_UNMET interception when redline is missing:
        # `run_spatial_syntax_analysis` requires M1_REDLINE_VERIFIED -> returns structured remediation
        prereq_res = pipe.execute("run_spatial_syntax_analysis", {}, ctx_sbx, call_id="c_prereq_syntax")
        assert prereq_res["status"] == "prerequisite_unmet"
        assert prereq_res["reason_code"] == "PREREQUISITE_UNMET"
        assert prereq_res["result"]["missing_milestone"] == "M1_REDLINE_VERIFIED"
        assert any(a["kind"] == "open_redline_drawer" for a in prereq_res["ui_actions"])
        assert prereq_res["interactive_card"]["card_type"] == "prerequisite_blocker"

        # `propose_ui_action` emits ui_actions & interactive_card
        ui_res = pipe.execute(
            "propose_ui_action",
            {
                "kind": "open_redline_drawer",
                "label": "在地图上绘制红线",
                "primary": True,
                "card_title": "请先划定研究红线",
                "card_summary": "点击下方按钮即可在 2D 顶视图直接绘制红线。",
            },
            ctx_bal,
            call_id="c_ui_act",
        )
        assert ui_res["status"] == "ok"
        assert len(ui_res["ui_actions"]) == 1
        assert ui_res["ui_actions"][0]["kind"] == "open_redline_drawer"
        assert ui_res["interactive_card"]["title"] == "请先划定研究红线"

        # `query_statutory_rag` wraps retrieve_rag_context cleanly
        with patch(
            "src.engines.rag_engine.retrieve_rag_context",
            return_value=[{"id": "GB50180-1", "source": "城市居住区规划设计标准", "score": 0.92, "content": "大寒日日照时数不应低于2小时。"}],
        ):
            rag_res = pipe.execute("query_statutory_rag", {"query": "住宅日照标准", "top_k": 3}, ctx_bal, call_id="c_rag")
        assert rag_res["status"] == "ok"
        assert rag_res["result"]["hit_count"] == 1
        assert rag_res["result"]["citations"][0]["id"] == "GB50180-1"

        # `geocode_place_and_propose_redline` resolves built-in city preset and emits fly_to + open_redline_drawer
        geo_res = pipe.execute("geocode_place_and_propose_redline", {"place_name": "成都"}, ctx_bal, call_id="c_geo")
        assert geo_res["status"] == "ok"
        kinds = {a["kind"] for a in geo_res["ui_actions"]}
        assert {"fly_to", "open_redline_drawer"} <= kinds
        assert geo_res["interactive_card"] is not None
    finally:
        _close_engine(engine)


# ── 3. Preset Redline Provenance Unblocking ──────────────────────────────────


def test_preset_seed_redline_unblocked_with_warning_flag(tmp_path, monkeypatch):
    engine, _folder = _seed_empty_project(tmp_path, monkeypatch, pid="preset_diag_site")
    try:
        db = engine._get_connection("preset_diag_site")
        db.execute(
            """
            INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
            VALUES (1, '教学预设范围', 500000.0, 104.080, 30.665, 104.090, 30.675,
                    ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675))
            """
        )
        rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
        db.execute(
            "INSERT OR REPLACE INTO stage_bus(stage_code, key, payload_json, updated_at) VALUES ('00', 'layer_source_boundary', ?, 1.0)",
            [json.dumps({"origin": "preset_seed", "count": 1, "revision": rev, "file": "preset.geojson"})],
        )
        ver = engine.get_project_version("preset_diag_site")

        # S2 quantitative diagnosis accepts preset_seed with preset_boundary_warning=True
        diag = run_quantitative_diagnosis(engine, "preset_diag_site", rev, ver)
        assert diag["preset_boundary_warning"] is True
        assert diag["boundary_revision"] == rev

        # Unverified origin is STILL rejected with 409
        db.execute(
            "INSERT OR REPLACE INTO stage_bus(stage_code, key, payload_json, updated_at) VALUES ('00', 'layer_source_boundary', ?, 2.0)",
            [json.dumps({"origin": "unknown_origin", "count": 1, "revision": rev})],
        )
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            run_quantitative_diagnosis(engine, "preset_diag_site", rev, ver)
        assert exc_info.value.status_code == 409
    finally:
        _close_engine(engine, pid="preset_diag_site")


# ── 4. HTTP Endpoints: `/system/project-readiness`, `ui_context`, & SSE Events ─


def test_http_readiness_ui_context_validation_and_sse_ui_action_events(tmp_path, monkeypatch):
    engine, _folder = _seed_empty_project(tmp_path, monkeypatch)
    app = backend_main.create_app()

    try:
        with TestClient(app, headers={"X-UD-Token": "test-tok"}) as client:
            backend_main._spatial_warmup_done.wait(10.0)

            # 1. GET /api/v1/system/project-readiness
            rd_res = client.get("/api/v1/system/project-readiness", params={"project_id": PID})
            assert rd_res.status_code == 200, rd_res.text
            rd = rd_res.json()
            assert rd["project_id"] == PID
            assert rd["redline_status"] == "missing"
            assert rd["current_milestone"] == "M1_REDLINE_VERIFIED"
            assert len(rd["milestones"]) == 7
            assert len(rd["blockers"]) >= 1

            # 2. POST /sessions rejects unknown field inside ui_context (StrictBody extra="forbid")
            bad_ctx = client.post(
                "/api/v1/harness-core/agent/sessions",
                json={
                    "project_id": PID,
                    "provider_mode": "gemini_direct",
                    "ui_context": {"active_view": "site", "bogus_field": 123},
                },
            )
            assert bad_ctx.status_code == 422

            # 3. POST /sessions accepts valid ui_context
            sess_res = client.post(
                "/api/v1/harness-core/agent/sessions",
                json={
                    "project_id": PID,
                    "title": "0到1引导测试",
                    "mode": "general",
                    "permission_preset": "auto_sandbox",
                    "provider_mode": "gemini_direct",
                    "allow_remote_summary": True,
                    "public_data_confirmed": True,
                    "ui_context": {
                        "active_view": "site",
                        "active_tab": "intake",
                        "active_stage": "00",
                        "map_zoom": 13.5,
                    },
                },
            )
            assert sess_res.status_code == 200, sess_res.text
            sid = sess_res.json()["session_id"]

            # 4. POST /sessions/{id}/turn/stream injects <workspace_state_snapshot> AND emits
            #    named `ui_action` & `interactive_card` SSE events from BOTH `propose_ui_action`
            #    AND `PREREQUISITE_UNMET` interception!
            captured_messages: list[list[dict[str, Any]]] = []
            replies = [
                _tc_reply("c_load_core", "load_tool_pack", {"pack_id": "pack_core_workflow_stages"}),
                _tc_reply("c_try_syntax", "run_spatial_syntax_analysis", {}),
                _tc_reply(
                    "c_propose",
                    "propose_ui_action",
                    {
                        "kind": "open_redline_drawer",
                        "label": "点击在地图绘制红线",
                        "primary": True,
                        "card_title": "请先划定研究红线",
                        "card_summary": "完成红线绘制后，我即可为您自动拉取路网并运行空间句法。",
                    },
                ),
                _final_reply("已为您准备好绘制红线的快捷按钮，点击上方卡片即可开始。"),
            ]
            call_idx = {"i": 0}

            def _fake_llm(**kwargs):
                captured_messages.append(list(kwargs.get("messages") or []))
                r = replies[call_idx["i"]]
                call_idx["i"] += 1
                return r

            with patch("desktop.backend.harness_core.agent_loop.call_tool_chat_turn", side_effect=_fake_llm):
                sse_res = client.post(
                    f"/api/v1/harness-core/agent/sessions/{sid}/turn/stream",
                    json={
                        "project_id": PID,
                        "message": "帮我运行空间句法分析",
                        "ui_context": {
                            "active_view": "diagnosis",
                            "active_tab": "syntax",
                            "active_stage": "04",
                        },
                    },
                )
                assert sse_res.status_code == 200, sse_res.text
                frames = _parse_sse_frames(sse_res.text)

            # Verify live <workspace_state_snapshot> was injected on every LLM turn with updated ui_context
            assert len(captured_messages) == 4
            for msgs in captured_messages:
                sys_texts = [str(m.get("content") or "") for m in msgs if m.get("role") == "system"]
                assert any("<workspace_state_snapshot>" in t and "active_view=diagnosis" in t for t in sys_texts)

            # Verify named `interactive_card` and `ui_action` SSE events were emitted
            event_names = [e for e, _d in frames]
            assert "interactive_card" in event_names
            assert "ui_action" in event_names
            assert "turn_complete" in event_names

            card_events = [d for e, d in frames if e == "interactive_card"]
            action_events = [d for e, d in frames if e == "ui_action"]
            # One from PREREQUISITE_UNMET on run_spatial_syntax_analysis + one from propose_ui_action
            assert any(c.get("missing_milestone") == "M1_REDLINE_VERIFIED" for c in card_events)
            assert any(c.get("title") == "请先划定研究红线" for c in card_events)
            assert any(a.get("kind") == "open_redline_drawer" for a in action_events)
    finally:
        _close_engine(engine)
