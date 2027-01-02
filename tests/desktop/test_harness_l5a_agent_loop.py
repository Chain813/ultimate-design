"""Offline tests for L5-A Gemini-first tool_calls gateway, AutonomousAgentRuntime, and /api/v1/harness-core/agent routes.

Covers:
  - `gateway.call_tool_chat_turn()` native OpenAI `tool_calls` parsing for `gemini_direct`,
    `urbandraw_relay`, `deepseek`, and `custom_openai` (`UD_CUSTOM_OPENAI_BASE_URL` / `UD_CUSTOM_OPENAI_MODEL`),
    vision `image_url` handling (preserved on Gemini, stripped/noted on `deepseek`),
    `gemini-helium` default & `gemini-4-hydrogen` alias, `ollama_local` rejection,
    `CourseTemplateStore` `manual_only` 403 block, and `UsageLedgerStore` recording (`skill_id="l5_agent_turn"`).
  - Multi-turn mock autonomous loop: dynamic `load_tool_pack("pack_statutory")` expanding next-turn tools ->
    `evaluate_s4_massing` -> `check_sunlight_and_fire` (`blocked`) -> `optimize_s4_massing_params` ->
    `check_sunlight_and_fire` (`ok`) -> `save_s4_massing_study` (`waiting_approval` in `balanced`) ->
    `resolve_approval(..., decision="approve")` -> executes save -> `completed` synthesis.
  - 3-repeat Doom-Loop detector -> `paused_doom_loop`.
  - Deterministic Auto-Compaction -> retains ALL `receipt_id`s + `compaction` event + `agent_compaction` ledger log.
  - Optional `soft_budget_cny` -> `waiting_continue` -> resume via `continue_from_pause=True`.
  - Real `create_app()` mount check across all 6 endpoint groups + named SSE `/turn/stream` events +
    422 rejection of `ollama_local`, restoring `runtime_adapter._ACTIVE_PROJECT_ID` and stubbing
    `_warmup_spatial_engine_bg` so zero cross-test pollution occurs.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from desktop.backend import main as backend_main
from desktop.backend.harness_core.agent_loop import AutonomousAgentRuntime
from desktop.backend.harness_core.gateway import (
    DEFAULT_GEMINI_AGENT_MODEL,
    call_tool_chat_turn,
    normalize_agent_model,
)
from desktop.backend.harness_core.observability import UsageLedgerStore
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_s5.course_templates import (
    CourseTemplateStore,
    build_default_course_template,
)
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.routers import urban_draw as ud_router
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l5a_agent_loop_site"
SAMPLE_DATA_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def _mock_chat_http_response(
    *,
    model: str,
    content: str | None = "",
    tool_calls: list[dict[str, Any]] | None = None,
    inp: int = 120,
    out: int = 40,
    charge: str | None = None,
):
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    raw = json.dumps({
        "model": model,
        "usage": {"prompt_tokens": inp, "completion_tokens": out, "total_tokens": inp + out},
        "choices": [{"message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
    }, ensure_ascii=False).encode("utf-8")

    class _Resp:
        status = 200

        def read(self, _n: int = -1) -> bytes:
            return raw

        def getheader(self, name: str, default=None):
            if name.lower() == "x-ud-charged-yuan":
                return charge
            return default

    return _Resp()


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


def _seed_agent_project(tmp_path: Path):
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L5A自主智能体测试工程", city="成都", clone_default=False)
    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    engine.ensure_project_initialized(PID)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L5A红线', 500000.0, 104.080, 30.665, 104.090, 30.675,
                ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675));
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (101, '核心测试地块', 12000.0, 104.0820, 30.6690, 104.0832, 30.6699,
                ST_MakeEnvelope(104.0820, 30.6690, 104.0832, 30.6699));
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 5.0, 16.0, FALSE, 'normal', '', '', 400.0, 104.0822, 30.6691, 104.0826, 30.6693,
                ST_MakeEnvelope(104.0822, 30.6691, 104.0826, 30.6693));
    """)
    db.execute("CHECKPOINT")
    return engine, folder


def _tc_reply(
    call_id: str,
    name: str,
    args: dict[str, Any],
    *,
    content: str = "",
    provider: str = "gemini_direct",
    model: str = "gemini-helium",
    cost: float = 0.0002,
) -> dict[str, Any]:
    raw_args = json.dumps(args, ensure_ascii=False)
    return {
        "call_id": f"llm_{call_id}",
        "trace_id": "tr_agent_test",
        "provider": provider,
        "model": model,
        "content": content,
        "tool_calls": [{"id": call_id, "name": name, "arguments_dict": args, "raw_arguments": raw_args}],
        "finish_reason": "tool_calls",
        "usage": {"input_tokens": 180, "output_tokens": 40, "cache_read_tokens": 0, "total_tokens": 220},
        "estimated_cost_cny": cost,
        "latency_ms": 25,
        "raw_message": {
            "role": "assistant",
            "content": content or None,
            "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": raw_args}}],
        },
        "images_stripped": 0,
    }


def _final_reply(content: str, *, provider: str = "gemini_direct", model: str = "gemini-helium", cost: float = 0.0003) -> dict[str, Any]:
    return {
        "call_id": "llm_final",
        "trace_id": "tr_agent_test",
        "provider": provider,
        "model": model,
        "content": content,
        "tool_calls": [],
        "finish_reason": "stop",
        "usage": {"input_tokens": 200, "output_tokens": 60, "cache_read_tokens": 0, "total_tokens": 260},
        "estimated_cost_cny": cost,
        "latency_ms": 30,
        "raw_message": {"role": "assistant", "content": content},
        "images_stripped": 0,
    }


# ── 1. Multi-Provider Gateway `call_tool_chat_turn` + Vision + Alias + Ledger ──

def test_gateway_tool_chat_turn_providers_vision_alias_and_ledger(tmp_path, monkeypatch):
    assert DEFAULT_GEMINI_AGENT_MODEL == "gemini-helium"
    assert normalize_agent_model("gemini-4-hydrogen") == "gemini-helium"

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-ds-key")
    monkeypatch.setenv("UD_CUSTOM_OPENAI_BASE_URL", "http://127.0.0.1:18080/v1")
    monkeypatch.setenv("UD_CUSTOM_OPENAI_MODEL", "qwen-custom-tools")

    vision_messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "请检查地块日照阴影"},
            {"type": "image_url", "image_url": {"url": SAMPLE_DATA_URL}},
        ],
    }]
    sample_tools = [{
        "type": "function",
        "function": {
            "name": "search_tools",
            "description": "Search catalog",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }]
    tc_payload = [{
        "id": "call_1",
        "type": "function",
        "function": {"name": "search_tools", "arguments": json.dumps({"query": "sunlight"})},
    }]

    # 1) gemini_direct with legacy alias -> gemini-helium, keeps image_url
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_chat_http_response(
            model="gemini-helium", content="", tool_calls=tc_payload, inp=260, out=35,
        )
        r_gem = call_tool_chat_turn(
            messages=vision_messages,
            tools=sample_tools,
            provider_mode="gemini_direct",
            model="gemini-4-hydrogen",
            project_id=PID,
            folder=tmp_path,
            opt_in=True,
            public_data=True,
            trace_id="tr_l5a_gw",
        )
        assert r_gem["provider"] == "gemini_direct"
        assert r_gem["model"] == "gemini-helium"
        assert r_gem["images_stripped"] == 0
        assert r_gem["tool_calls"][0]["name"] == "search_tools"
        assert r_gem["tool_calls"][0]["arguments_dict"] == {"query": "sunlight"}

    # 2) urbandraw_relay with explicit X-UD-Charged-Yuan header
    monkeypatch.setattr(ud_router, "get_urban_draw_session", lambda: {"connected": True, "api_origin": "https://draw.239020.xyz"})
    monkeypatch.setattr(ud_router, "get_active_urban_draw_device_token", lambda _origin: "test-ud-token")
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_chat_http_response(
            model="gemini-helium", content="", tool_calls=tc_payload, inp=240, out=30, charge="0.0015",
        )
        r_relay = call_tool_chat_turn(
            messages=vision_messages,
            tools=sample_tools,
            provider_mode="urbandraw_relay",
            model="gemini-helium",
            project_id=PID,
            folder=tmp_path,
            opt_in=True,
            public_data=True,
            trace_id="tr_l5a_gw",
        )
        assert r_relay["provider"] == "urbandraw_relay"
        assert r_relay["estimated_cost_cny"] == pytest.approx(0.0015, abs=1e-6)

    # 3) deepseek strips image_url parts with note
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_chat_http_response(
            model="deepseek-chat", content="", tool_calls=tc_payload, inp=150, out=25,
        )
        r_ds = call_tool_chat_turn(
            messages=vision_messages,
            tools=sample_tools,
            provider_mode="deepseek",
            project_id=PID,
            folder=tmp_path,
            opt_in=True,
            public_data=True,
            trace_id="tr_l5a_gw",
        )
        assert r_ds["provider"] == "deepseek"
        assert r_ds["images_stripped"] >= 1
        sent_body = json.loads(https.return_value.request.call_args.args[2])
        assert "image_url" not in json.dumps(sent_body["messages"])

    # 4) custom_openai via loopback HTTP endpoint
    with patch("http.client.HTTPConnection") as http_conn:
        http_conn.return_value.getresponse.return_value = _mock_chat_http_response(
            model="qwen-custom-tools", content="", tool_calls=tc_payload, inp=100, out=20,
        )
        r_custom = call_tool_chat_turn(
            messages=[{"role": "user", "content": "查询日照工具"}],
            tools=sample_tools,
            provider_mode="custom_openai",
            project_id=PID,
            folder=tmp_path,
            trace_id="tr_l5a_gw",
        )
        assert r_custom["provider"] == "custom_openai"
        assert r_custom["model"] == "qwen-custom-tools"
        assert r_custom["tool_calls"][0]["name"] == "search_tools"

    # 5) ollama_local MUST be rejected on L5-A call_tool_chat_turn
    with pytest.raises(ContractError) as exc_ol:
        call_tool_chat_turn(
            messages=[{"role": "user", "content": "hi"}],
            provider_mode="ollama_local",
            project_id=PID,
            folder=tmp_path,
        )
    assert exc_ol.value.code == "INVALID_PROVIDER_MODE"

    # 6) UsageLedgerStore records all 4 ok calls + 1 rejected ollama_local error under skill_id="l5_agent_turn"
    summary = UsageLedgerStore(tmp_path, PID).summary()
    assert summary["total_calls"] == 5
    assert summary["ok_calls"] == 4
    assert summary["error_calls"] == 1
    assert "l5_agent_turn" in summary["by_skill"]

    # 7) CourseTemplateStore manual_only blocks with StoreError(403, COURSE_POLICY_VIOLATION)
    tpl = build_default_course_template("手工作业课程")
    tpl["allowed_ai_modes"] = ["manual_only"]
    CourseTemplateStore(tmp_path, PID).save_template(tpl)
    with pytest.raises(StoreError) as exc_pol:
        call_tool_chat_turn(
            messages=[{"role": "user", "content": "hi"}],
            provider_mode="gemini_direct",
            project_id=PID,
            folder=tmp_path,
            opt_in=True,
            public_data=True,
        )
    assert exc_pol.value.status_code == 403
    assert exc_pol.value.code == "COURSE_POLICY_VIOLATION"


# ── 2. Multi-Turn Autonomous Self-Correction, Dynamic Pack Load & Approval Resume ──

def test_autonomous_loop_self_correction_approval_pause_resume_and_dynamic_pack(tmp_path):
    engine, folder = _seed_agent_project(tmp_path)
    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)

    runtime = AutonomousAgentRuntime(folder, PID, engine=engine)
    sess = runtime.create_session(
        title="核心地块自主优化测试",
        mode="general",
        permission_preset="balanced",
        provider_mode="gemini_direct",
        model="gemini-helium",
        allow_remote_summary=True,
        public_data_confirmed=True,
    )
    sid = sess["session_id"]
    assert "pack_statutory" not in sess["loaded_packs"]

    seen_tool_names_by_turn: list[set[str]] = []
    sunlight_checks = {"count": 0}
    pipe = runtime._get_pipeline()
    orig_exec = pipe.execute

    def _mock_exec(
        tool_name,
        arguments,
        ctx,
        *,
        turn_snapshot=None,
        call_id=None,
        approved=False,
        timeout_s=None,
    ):
        if tool_name == "check_sunlight_and_fire":
            sunlight_checks["count"] += 1
            if sunlight_checks["count"] == 1:
                return {
                    "call_id": call_id or "c_sf_1",
                    "tool_name": tool_name,
                    "pack_id": "pack_statutory",
                    "risk_level": "read_only",
                    "status": "blocked",
                    "guard_decision": "approve",
                    "reason_code": "FIRE_SEPARATION_VIOLATION",
                    "receipt_id": "rcpt_sf_blocked",
                    "result": {"status": "blocked", "reason_code": "FIRE_SEPARATION_VIOLATION", "receipt_id": "rcpt_sf_blocked"},
                    "llm_result": {"status": "blocked", "reason_code": "FIRE_SEPARATION_VIOLATION", "receipt_id": "rcpt_sf_blocked"},
                    "llm_content": json.dumps({"status": "blocked", "reason_code": "FIRE_SEPARATION_VIOLATION", "receipt_id": "rcpt_sf_blocked"}),
                    "overlay_geojson": None,
                    "overlay_summary": None,
                    "artifact_images": [],
                    "estimated_cost_cny": 0.0,
                    "duration_ms": 12,
                    "truncated": False,
                }
            return {
                "call_id": call_id or "c_sf_2",
                "tool_name": tool_name,
                "pack_id": "pack_statutory",
                "risk_level": "read_only",
                "status": "ok",
                "guard_decision": "approve",
                "reason_code": "OK",
                "receipt_id": "rcpt_sf_ok",
                "result": {"status": "ok", "reason_code": "OK", "receipt_id": "rcpt_sf_ok"},
                "llm_result": {"status": "ok", "reason_code": "OK", "receipt_id": "rcpt_sf_ok"},
                "llm_content": json.dumps({"status": "ok", "reason_code": "OK", "receipt_id": "rcpt_sf_ok"}),
                "overlay_geojson": None,
                "overlay_summary": None,
                "artifact_images": [],
                "estimated_cost_cny": 0.0,
                "duration_ms": 14,
                "truncated": False,
            }
        return orig_exec(
            tool_name,
            arguments,
            ctx,
            turn_snapshot=turn_snapshot,
            call_id=call_id,
            approved=approved,
            timeout_s=timeout_s,
        )

    scripted_replies = [
        _tc_reply("t1", "load_tool_pack", {"pack_ids": ["pack_editing_massing", "pack_statutory"]}),
        _tc_reply("t2", "evaluate_s4_massing", {"parcel_ref": "plot_101", "include_rag": False}),
        _tc_reply("t3", "check_sunlight_and_fire", {"parcel_ref": "plot_101"}),
        _tc_reply("t4", "optimize_s4_massing_params", {"parcel_ref": "plot_101", "check_sunlight_fire": True, "max_candidates": 12}),
        _tc_reply("t5", "check_sunlight_and_fire", {"parcel_ref": "plot_101"}),
        _tc_reply("t6", "save_s4_massing_study", {"parcel_ref": "plot_101", "title": "优化合规方案"}),
        _final_reply("已完成优化并保存方案，日照消防已从 blocked 修复为 ok（rcpt_sf_ok）。"),
    ]
    call_idx = {"i": 0}

    def _fake_llm(**kwargs):
        names = {t["function"]["name"] for t in (kwargs.get("tools") or [])}
        seen_tool_names_by_turn.append(names)
        reply = scripted_replies[call_idx["i"]]
        call_idx["i"] += 1
        return reply

    try:
        with patch("desktop.backend.harness_core.agent_loop.call_tool_chat_turn", side_effect=_fake_llm), \
                patch.object(pipe, "execute", new=_mock_exec), \
                patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
            paused = runtime.run_turn(sid, message="评估 plot_101 并修复日照消防后保存方案")

            # Turn 1 did NOT have check_sunlight_and_fire; Turn 2 DID after dynamic load_tool_pack!
            assert "check_sunlight_and_fire" not in seen_tool_names_by_turn[0]
            assert "check_sunlight_and_fire" in seen_tool_names_by_turn[1]
            assert "save_s4_massing_study" in seen_tool_names_by_turn[1]

            assert paused["status"] == "waiting_approval"
            assert len(paused["pending_approvals"]) == 1
            appr = paused["pending_approvals"][0]
            assert appr["tool_name"] == "save_s4_massing_study"

            # Human approves -> executes save & finishes synthesis
            done = runtime.resolve_approval(
                sid,
                approval_id=appr["approval_id"],
                decision="approve",
                resume=True,
            )
            assert done["status"] == "completed"
            assert done["pending_approvals"] == []
            assert any("rcpt_sf_ok" in (m.get("content") or "") for m in done["messages"] if m.get("role") == "assistant")
            assert any(tc["tool_name"] == "save_s4_massing_study" and tc["status"] == "ok" for tc in done["tool_calls"])

        engine._connections.pop(PID).close()
        assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
        engine._get_connection(PID)
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()


# ── 3. Doom-Loop Detector, Auto-Compaction & Soft-Budget Pause/Resume ──

def test_doom_loop_auto_compaction_and_soft_budget_pause_resume(tmp_path):
    engine, folder = _seed_agent_project(tmp_path)
    runtime = AutonomousAgentRuntime(folder, PID, engine=engine)

    try:
        # 3a. 3-repeat identical failing/denied call -> paused_doom_loop
        s_dl = runtime.create_session(
            title="Doom-Loop测试",
            mode="parcel_massing",
            permission_preset="read_only",
            provider_mode="gemini_direct",
            allow_remote_summary=True,
            public_data_confirmed=True,
        )
        with patch(
            "desktop.backend.harness_core.agent_loop.call_tool_chat_turn",
            side_effect=[
                _tc_reply("dl1", "save_s4_massing_study", {"parcel_ref": "plot_101"}),
                _tc_reply("dl2", "save_s4_massing_study", {"parcel_ref": "plot_101"}),
                _tc_reply("dl3", "save_s4_massing_study", {"parcel_ref": "plot_101"}),
            ],
        ):
            out_dl = runtime.run_turn(s_dl["session_id"], message="重复测试")
        assert out_dl["status"] == "paused_doom_loop"

        # 3b. Auto-Compaction preserves ALL receipt_ids & emits compaction event
        s_cmp = runtime.create_session(
            title="压缩测试",
            mode="general",
            permission_preset="balanced",
            provider_mode="gemini_direct",
            allow_remote_summary=True,
            public_data_confirmed=True,
            config={"context_budget_tokens": 180},
        )
        long_text = "历史分析摘要 " * 40
        replies_cmp = [
            _tc_reply("cp1", "search_tools", {"query": "sunlight"}, content=long_text),
            _tc_reply("cp2", "search_tools", {"query": "far"}, content=long_text),
            _tc_reply("cp3", "search_tools", {"query": "gvi"}, content=long_text),
            _tc_reply("cp4", "search_tools", {"query": "water"}, content=long_text),
            _tc_reply("cp5", "search_tools", {"query": "roads"}, content=long_text),
            _final_reply("摘要已完成"),
        ]
        idx_cmp = {"i": 0}
        with patch(
            "desktop.backend.harness_core.agent_loop.call_tool_chat_turn",
            side_effect=lambda **_kw: replies_cmp[idx_cmp.__setitem__("i", idx_cmp["i"] + 1) or (idx_cmp["i"] - 1)],
        ):
            out_cmp = runtime.run_turn(s_cmp["session_id"], message="长上下文压缩测试")
        assert out_cmp["status"] == "completed"
        ev_names = {e["event"] if isinstance(e, dict) else str(e) for e in (out_cmp.get("last_events") or [])}
        assert "compaction" in ev_names
        # Ensure persisted tool_call receipt_ids are preserved in ledger / compaction message
        ledger_events = UsageLedgerStore(folder, PID).summary(limit_events=50)["recent_events"]
        assert any(e.get("event_type") == "agent_compaction" for e in ledger_events)
        orig_receipts = {tc["receipt_id"] for tc in out_cmp["tool_calls"] if tc.get("receipt_id")}
        compacted_blob = json.dumps(out_cmp["messages"], ensure_ascii=False)
        for rid in orig_receipts:
            assert rid in compacted_blob

        # 3c. Optional soft_budget_cny -> waiting_continue -> continue_from_pause=True
        s_sb = runtime.create_session(
            title="软预算暂停测试",
            mode="general",
            permission_preset="balanced",
            provider_mode="gemini_direct",
            soft_budget_cny=0.0005,
            allow_remote_summary=True,
            public_data_confirmed=True,
        )
        sb_replies = [
            _tc_reply("sb1", "search_tools", {"query": "plot"}, cost=0.0008),
            _final_reply("继续执行后顺利完成。"),
        ]
        idx_sb = {"i": 0}
        with patch(
            "desktop.backend.harness_core.agent_loop.call_tool_chat_turn",
            side_effect=lambda **_kw: sb_replies[idx_sb.__setitem__("i", idx_sb["i"] + 1) or (idx_sb["i"] - 1)],
        ):
            paused_sb = runtime.run_turn(s_sb["session_id"], message="预算暂停测试")
            assert paused_sb["status"] == "waiting_continue"
            sb_events = {e["event"] if isinstance(e, dict) else str(e) for e in (paused_sb.get("last_events") or [])}
            assert "soft_pause" in sb_events
            resumed_sb = runtime.run_turn(s_sb["session_id"], continue_from_pause=True)
            assert resumed_sb["status"] == "completed"
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()


# ── 4. Real FastAPI `create_app()` Mount Check, SSE Stream & Ollama Rejection ──

def test_create_app_agent_routes_sse_stream_and_ollama_rejection(tmp_path, monkeypatch):
    auth_hdr = "test-l5a"
    monkeypatch.setenv("UD_SESSION_TOKEN", auth_hdr)
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: backend_main._spatial_warmup_done.set())

    engine, folder = _seed_agent_project(tmp_path)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    ws_path = folder / "workspace.duckdb"
    app = backend_main.create_app()

    try:
        with TestClient(app, headers={"X-UD-Token": auth_hdr}) as client:
            backend_main._spatial_warmup_done.wait(10.0)
            engine._connections.pop(PID).close()
            ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            # 1. GET /tools/catalog -> base 7 packs / 37 tools (+ optional extension packs such as pack_modeling_dcc)
            cat_res = client.get("/api/v1/harness-core/agent/tools/catalog", params={"project_id": PID})
            assert cat_res.status_code == 200, cat_res.text
            cat = cat_res.json()
            assert cat["total_tools"] >= 37
            assert len(cat["packs"]) >= 7
            pack_ids = {p["pack_id"] for p in cat["packs"]}
            if "pack_modeling_dcc" in pack_ids:
                assert cat["total_tools"] >= 47
                assert len(cat["packs"]) >= 8
            assert cat["catalog_check"]["ok"] is True

            # 2. POST /sessions rejects ollama_local with 422
            bad_sess = client.post("/api/v1/harness-core/agent/sessions", json={
                "project_id": PID,
                "provider_mode": "ollama_local",
            })
            assert bad_sess.status_code == 422

            # 3. POST /sessions creates session with gemini-helium default
            sess_res = client.post("/api/v1/harness-core/agent/sessions", json={
                "project_id": PID,
                "title": "SSE路由测试",
                "mode": "parcel_massing",
                "permission_preset": "balanced",
                "provider_mode": "gemini_direct",
                "allow_remote_summary": True,
                "public_data_confirmed": True,
            })
            assert sess_res.status_code == 200, sess_res.text
            sess = sess_res.json()
            sid = sess["session_id"]
            assert sess["model"] == "gemini-helium"

            # 4. GET /sessions & GET /sessions/{sid}
            assert len(client.get("/api/v1/harness-core/agent/sessions", params={"project_id": PID}).json()["items"]) == 1
            assert client.get(f"/api/v1/harness-core/agent/sessions/{sid}", params={"project_id": PID}).status_code == 200

            # 5. POST /sessions/{sid}/turn/stream (SSE) -> pauses on approval_required
            stream_replies = [
                _tc_reply("st1", "search_tools", {"query": "sunlight"}),
                _tc_reply("st2", "save_s4_massing_study", {"parcel_ref": "plot_101", "title": "SSE体块"}),
                _final_reply("SSE 流程全部完成"),
            ]
            s_idx = {"i": 0}
            with patch(
                "desktop.backend.harness_core.agent_loop.call_tool_chat_turn",
                side_effect=lambda **_kw: stream_replies[s_idx.__setitem__("i", s_idx["i"] + 1) or (s_idx["i"] - 1)],
            ):
                sse_res = client.post(
                    f"/api/v1/harness-core/agent/sessions/{sid}/turn/stream",
                    json={"project_id": PID, "message": "执行 SSE 审批测试"},
                )
                assert sse_res.status_code == 200, sse_res.text
                frames = _parse_sse_frames(sse_res.text)
                event_names = [e for e, _d in frames]
                assert "turn_start" in event_names
                assert "tool_call" in event_names
                assert "tool_result" in event_names
                assert "approval_required" in event_names
                assert "turn_complete" in event_names

                appr_payload = next(d for e, d in frames if e == "approval_required")
                appr_id = appr_payload.get("approval_id") or appr_payload["data"]["approval_id"]

                # 6. POST /sessions/{sid}/approve resumes and completes
                app_res = client.post(
                    f"/api/v1/harness-core/agent/sessions/{sid}/approve",
                    json={"project_id": PID, "approval_id": appr_id, "decision": "approve", "resume": True},
                )
                assert app_res.status_code == 200, app_res.text
                assert app_res.json()["status"] == "completed"

            # 7. POST /sessions/{sid}/turn (sync) & POST /sessions/{sid}/cancel
            s2 = client.post("/api/v1/harness-core/agent/sessions", json={
                "project_id": PID,
                "provider_mode": "gemini_direct",
                "allow_remote_summary": True,
                "public_data_confirmed": True,
            }).json()["session_id"]
            cancel_res = client.post(f"/api/v1/harness-core/agent/sessions/{s2}/cancel", json={"project_id": PID})
            assert cancel_res.status_code == 200
            assert cancel_res.json()["status"] == "cancelled"

            with patch("desktop.backend.harness_core.agent_loop.call_tool_chat_turn", return_value=_final_reply("sync ok")):
                s3 = client.post("/api/v1/harness-core/agent/sessions", json={
                    "project_id": PID,
                    "provider_mode": "gemini_direct",
                    "allow_remote_summary": True,
                    "public_data_confirmed": True,
                }).json()["session_id"]
                sync_res = client.post(f"/api/v1/harness-core/agent/sessions/{s3}/turn", json={"project_id": PID, "message": "sync"})
                assert sync_res.status_code == 200
                assert sync_res.json()["status"] == "completed"

            # Workspace DB byte-identical
            engine._connections.pop(PID).close()
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before
            engine._get_connection(PID)
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()


def test_cross_turn_lru_eviction_reload_replay_preserves_reloaded_pack(tmp_path: Path):
    """Multi-turn LRU eviction replay proof:
    Turn 1 loads 7 packs starting with `pack_global_regulations` so `pack_global_regulations` is evicted;
    Turn 2 reloads `pack_global_regulations`;
    Turn 3 replays `cfg['extra_loaded_packs']` and MUST keep `pack_global_regulations` visible!"""
    from desktop.backend.harness_core.tool_packs import build_default_registry

    engine, folder = _seed_agent_project(tmp_path)
    try:
        ext_reg = build_default_registry(include_extensions=True)
        svc = AutonomousAgentRuntime(folder, PID, engine=engine, registry=ext_reg)
        sess = svc.create_session(
            title="LRU Cross-Turn Replay Test",
            mode="general",
            permission_preset="balanced",
            provider_mode="gemini_direct",
            allow_remote_summary=True,
            public_data_confirmed=True,
        )
        sid = sess["session_id"]

        # Turn 1: load all 6 L6 packs in sequence (2 meta + 35 L6 = 37 > 36 -> evicts pack_global_regulations!)
        turn1_packs = [
            "pack_global_regulations",
            "pack_district_economics_rural",
            "pack_terrain_underground_infra",
            "pack_urban_health_check",
            "pack_planning_cartography",
            "pack_l6_cognition_benchmark",
        ]
        turn1_replies = [
            _tc_reply("t1_load", "load_tool_pack", {"pack_ids": turn1_packs}),
            _final_reply("Turn 1 loaded all 6 L6 packs."),
        ]
        t1_idx = {"i": 0}
        with patch(
            "desktop.backend.harness_core.agent_loop.call_tool_chat_turn",
            side_effect=lambda **_kw: turn1_replies[t1_idx.__setitem__("i", t1_idx["i"] + 1) or (t1_idx["i"] - 1)],
        ):
            svc.run_turn(sid, message="Load 6 L6 packs")

        sess_after_t1 = svc.get_session(sid)
        assert "pack_global_regulations" not in sess_after_t1["loaded_packs"]
        assert "pack_global_regulations" not in (sess_after_t1["config"].get("extra_loaded_packs") or [])

        # Turn 2: reload `pack_global_regulations` -> moves to MRU tail, evicting `pack_district_economics_rural`
        turn2_replies = [
            _tc_reply("t2_reload", "load_tool_pack", {"pack_id": "pack_global_regulations"}),
            _final_reply("Turn 2 reloaded pack_global_regulations."),
        ]
        t2_idx = {"i": 0}
        with patch(
            "desktop.backend.harness_core.agent_loop.call_tool_chat_turn",
            side_effect=lambda **_kw: turn2_replies[t2_idx.__setitem__("i", t2_idx["i"] + 1) or (t2_idx["i"] - 1)],
        ):
            svc.run_turn(sid, message="Reload global regulations")

        sess_after_t2 = svc.get_session(sid)
        assert "pack_global_regulations" in sess_after_t2["loaded_packs"]
        extra_t2 = sess_after_t2["config"].get("extra_loaded_packs") or []
        assert extra_t2[-1] == "pack_global_regulations"
        assert "pack_district_economics_rural" not in extra_t2

        # Turn 3: fresh `_build_agent_registry` replay MUST keep `pack_global_regulations` visible to LLM!
        turn3_seen_tools: list[str] = []

        def _turn3_llm(**kw):
            turn3_seen_tools.extend(
                str((t.get("function") or {}).get("name") or "")
                for t in (kw.get("tools") or [])
            )
            return _final_reply("Turn 3 verified visible tools.")

        with patch("desktop.backend.harness_core.agent_loop.call_tool_chat_turn", side_effect=_turn3_llm):
            svc.run_turn(sid, message="Verify global regulations remains visible")

        assert len(turn3_seen_tools) <= 36
        assert "evaluate_global_zoning_envelope" in turn3_seen_tools
        assert "list_global_regulation_packs" in turn3_seen_tools
        assert "solve_district_capacity_transfer" not in turn3_seen_tools
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()


def test_agent_loop_timeout_stops_remaining_tool_batch_and_skips_late_overlays(tmp_path: Path, monkeypatch):
    """When the first tool in a multi-tool batch times out, remaining calls are closed with
    PREVIOUS_TOOL_INTERRUPTED, session enters terminal error state, and no late overlays fire."""
    engine, folder = _seed_agent_project(tmp_path)
    try:
        runtime = AutonomousAgentRuntime(folder, PID, engine=engine)
        sess = runtime.create_session(
            title="Batch Timeout Guard",
            mode="general",
            permission_preset="balanced",
            provider_mode="gemini_direct",
            allow_remote_summary=True,
            public_data_confirmed=True,
        )
        sid = sess["session_id"]

        multi_call_reply = {
            "call_id": "llm_multi_timeout",
            "trace_id": "tr_agent_test",
            "provider": "gemini_direct",
            "model": "gemini-helium",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_timeout_1",
                    "name": "get_authorized_project_meta",
                    "arguments_dict": {},
                    "raw_arguments": "{}",
                },
                {
                    "id": "call_skipped_2",
                    "name": "inspect_site_data_quality",
                    "arguments_dict": {},
                    "raw_arguments": "{}",
                },
            ],
            "finish_reason": "tool_calls",
            "usage": {"input_tokens": 50, "output_tokens": 20, "cache_read_tokens": 0, "total_tokens": 70},
            "estimated_cost_cny": 0.0002,
            "latency_ms": 20,
            "raw_message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "call_timeout_1", "type": "function", "function": {"name": "get_authorized_project_meta", "arguments": "{}"}},
                    {"id": "call_skipped_2", "type": "function", "function": {"name": "inspect_site_data_quality", "arguments": "{}"}},
                ],
            },
            "images_stripped": 0,
        }

        pipe = runtime._get_pipeline()
        executed: list[str] = []

        def _timeout_first(tool_name, arguments, ctx, *, call_id=None, **kwargs):
            executed.append(tool_name)
            return {
                "call_id": call_id or "call_timeout_1",
                "tool_name": tool_name,
                "pack_id": "pack_perception",
                "risk_level": "read_only",
                "status": "error",
                "guard_decision": "approve",
                "reason_code": "TOOL_TIMEOUT",
                "receipt_id": "rcpt_timeout_1",
                "result": {"status": "error", "reason_code": "TOOL_TIMEOUT"},
                "llm_result": {"status": "error", "reason_code": "TOOL_TIMEOUT"},
                "llm_content": json.dumps({"status": "error", "reason_code": "TOOL_TIMEOUT"}),
                "overlay_geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None, "properties": {}}]},
                "overlay_summary": "late-overlay-must-be-skipped",
                "artifact_images": [],
                "estimated_cost_cny": 0.0,
                "duration_ms": 120,
                "truncated": False,
            }

        monkeypatch.setattr(pipe, "execute", _timeout_first)
        with patch("desktop.backend.harness_core.agent_loop.call_tool_chat_turn", return_value=multi_call_reply):
            events = list(runtime.run_turn_events(sid, message="Check project meta and quality"))

        assert executed == ["get_authorized_project_meta"]
        assert not any(ev.get("event") == "overlay_update" for ev in events)
        complete_ev = [ev for ev in events if ev.get("event") == "turn_complete"]
        assert complete_ev and complete_ev[-1]["data"]["reason_code"] == "TOOL_TIMEOUT"

        detail = runtime.get_session(sid)
        assert detail["status"] == "error"
        tool_msgs = {m["tool_call_id"]: m["content"] for m in detail["messages"] if m.get("role") == "tool"}
        assert "call_timeout_1" in tool_msgs and "TOOL_TIMEOUT" in tool_msgs["call_timeout_1"]
        assert "call_skipped_2" in tool_msgs and "PREVIOUS_TOOL_INTERRUPTED" in tool_msgs["call_skipped_2"]
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()
