"""Offline tests for L5-A ToolRegistry, AgentToolRegistry, catalog verifier, and 5-stage ToolExecutionPipeline.

Covers:
  - Rejecting duplicate tool names and schemas missing `additionalProperties: False`.
  - Strict JSON argument validation (required keys, types, ranges, enums, extra keys).
  - `AgentToolRegistry.capture_turn_snapshot()` restricting calls strictly to turn-visible tools,
    plus dynamic mid-session `load_pack("pack_statutory")`.
  - Monotonic guard precedence (`deny` > `ask` > `approve`):
      * `CourseTemplateStore` `manual_only` -> `deny` (`COURSE_POLICY_VIOLATION`, status `blocked`).
      * `balanced`: `read_only` -> `approve`, `proposal_write`/`external_write`/`paid_media` -> `ask`.
      * `read_only`: non-`read_only` -> `deny`.
      * `auto_sandbox`: `proposal_write` -> `approve`, `external_write` (`stage11_phasing_sync`
        `mode="commit"`) -> `ask`, `paid_media` -> `ask`.
  - Post-execute hygiene: extracts `overlay_geojson`, strips raw coordinate rings from LLM-facing
    `llm_content` (retaining `overlay_summary` + `receipt_id`), and enforces the `12_000`-char cap.
  - `verify_tool_catalog()` checks all 37 tools across 7 packs and exact 4-tool read-only MCP parity.
  - `workspace.duckdb` SHA-256 remains 0-byte unchanged.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import pytest

from desktop.backend.harness_core.tool_packs import build_default_registry
from desktop.backend.harness_core.tool_pipeline import (
    MAX_LLM_TOOL_OUTPUT_CHARS,
    GuardOutcome,
    ToolExecutionPipeline,
    merge_guard_outcomes,
)
from desktop.backend.harness_core.tool_registry import (
    AgentToolRegistry,
    ToolContext,
    ToolDef,
    ToolPack,
    ToolRegistry,
    ToolValidationError,
    validate_json_arguments,
    verify_tool_catalog,
)
from desktop.backend.harness_s5.course_templates import (
    CourseTemplateStore,
    build_default_course_template,
)
from desktop.backend.harness_s5.readonly_mcp import MCP_READONLY_TOOLS
from src.core import spatial_engine_v2 as spatial_v2

PID = "l5a_reg_pipe_site"


def _make_dummy_pack(pack_id: str = "pack_test") -> ToolPack:
    return ToolPack(
        pack_id=pack_id,
        title="测试工具包",
        description="用于单元测试的工具包。",
        default_loaded_for_modes=("general",),
    )


def _make_dummy_tool(
    name: str,
    *,
    pack_id: str = "pack_test",
    risk_level: str = "read_only",
    schema: dict[str, Any] | None = None,
    handler=None,
    skill_gate: str | None = None,
    risk_resolver=None,
) -> ToolDef:
    return ToolDef(
        name=name,
        pack_id=pack_id,
        title=f"Tool {name}",
        description=f"Deterministic test tool {name}.",
        input_schema=schema if schema is not None else {
            "type": "object",
            "properties": {
                "label": {"type": "string", "minLength": 1, "maxLength": 64},
                "count": {"type": "integer", "minimum": 1, "maximum": 10},
                "mode": {"type": "string", "enum": ["diff", "commit"]},
            },
            "additionalProperties": False,
        },
        risk_level=risk_level,  # type: ignore[arg-type]
        requires_approval_in_balanced=(risk_level != "read_only"),
        skill_gate=skill_gate,
        risk_resolver=risk_resolver,
        handler=handler or (lambda _ctx, args: {"status": "ok", "reason_code": "OK", "echo": args}),
    )


# ── 1. Registry Schema Hygiene & Duplicate Rejection ──

def test_registry_rejects_duplicate_names_and_open_schemas():
    reg = ToolRegistry()
    reg.register_pack(_make_dummy_pack())
    t1 = _make_dummy_tool("alpha_tool")
    reg.register_tool(t1)

    with pytest.raises(ValueError):
        reg.register_tool(_make_dummy_tool("alpha_tool"))

    # Missing additionalProperties: False must be rejected
    bad_schema_missing = {
        "type": "object",
        "properties": {"x": {"type": "string"}},
    }
    with pytest.raises(ValueError):
        reg.register_tool(_make_dummy_tool("open_schema_tool", schema=bad_schema_missing))

    # additionalProperties: True must also be rejected
    bad_schema_true = {
        "type": "object",
        "properties": {"x": {"type": "string"}},
        "additionalProperties": True,
    }
    with pytest.raises(ValueError):
        reg.register_tool(_make_dummy_tool("open_schema_true_tool", schema=bad_schema_true))

    # Strict argument validation rejects extra keys, wrong types, out-of-range ints, bad enum
    cleaned = validate_json_arguments(t1.input_schema, {"label": "ok", "count": 5, "mode": "diff"})
    assert cleaned == {"label": "ok", "count": 5, "mode": "diff"}

    for bad_args in (
        {"unexpected": 1},
        {"count": "5"},
        {"count": 99},
        {"mode": "overwrite"},
    ):
        with pytest.raises(ToolValidationError):
            validate_json_arguments(t1.input_schema, bad_args)


# ── 2. Dynamic Visibility & Turn Snapshot Isolation ──

def test_agent_tool_registry_turn_snapshot_and_dynamic_load_pack(tmp_path):
    reg = build_default_registry()
    agent_tools = AgentToolRegistry(reg, mode="general")

    initial_visible = agent_tools.visible_names()
    assert len(initial_visible) == 10
    assert "load_tool_pack" in initial_visible
    assert "check_sunlight_and_fire" not in initial_visible

    snapshot = agent_tools.capture_turn_snapshot()
    assert snapshot == frozenset(initial_visible)

    pipeline = ToolExecutionPipeline(reg)
    ctx = ToolContext(
        project_id=PID,
        project_dir=tmp_path,
        agent_tools=agent_tools,
        permission_preset="balanced",
    )

    # Calling a tool outside the captured turn snapshot is denied cleanly
    blocked = pipeline.execute(
        "check_sunlight_and_fire",
        {},
        ctx,
        turn_snapshot=snapshot,
        call_id="call_hidden_sf",
    )
    assert blocked["guard_decision"] == "deny"
    assert blocked["reason_code"] == "TOOL_NOT_VISIBLE_IN_TURN"
    assert blocked["status"] == "blocked"

    # Dynamically load pack_statutory via load_tool_pack
    loaded = pipeline.execute(
        "load_tool_pack",
        {"pack_id": "pack_statutory"},
        ctx,
        turn_snapshot=snapshot,
        call_id="call_load_stat",
    )
    assert loaded["status"] == "ok"
    assert "pack_statutory" in agent_tools.loaded_packs()

    # Old turn snapshot MUST still forbid check_sunlight_and_fire until next turn!
    still_blocked = pipeline.execute(
        "check_sunlight_and_fire",
        {},
        ctx,
        turn_snapshot=snapshot,
        call_id="call_old_snap",
    )
    assert still_blocked["guard_decision"] == "deny"
    assert still_blocked["reason_code"] == "TOOL_NOT_VISIBLE_IN_TURN"

    # New turn snapshot now exposes all pack_statutory tools
    next_snapshot = agent_tools.capture_turn_snapshot()
    assert "check_sunlight_and_fire" in next_snapshot
    assert "estimate_solar_microclimate" in next_snapshot
    assert "estimate_sponge_city_runoff" in next_snapshot


# ── 3. Monotonic Guard Precedence & Permission Presets ──

def test_monotonic_guard_precedence_and_course_policy_presets(tmp_path):
    # Pure precedence helper: deny > ask > approve > abstain
    assert merge_guard_outcomes([
        GuardOutcome("abstain"),
        GuardOutcome("approve"),
        GuardOutcome("ask"),
    ]).decision == "ask"
    assert merge_guard_outcomes([
        GuardOutcome("approve"),
        GuardOutcome("ask"),
        GuardOutcome("deny", "DENY_TEST"),
    ]).decision == "deny"

    reg = build_default_registry()
    reg.register_pack(_make_dummy_pack("pack_billing"))
    reg.register_tool(_make_dummy_tool(
        "mock_paid_render",
        pack_id="pack_billing",
        risk_level="paid_media",
    ))
    pipeline = ToolExecutionPipeline(reg)

    # 3a. Course policy `manual_only` denies even read_only tools with COURSE_POLICY_VIOLATION
    tpl = build_default_course_template("手工作业课程")
    tpl["allowed_ai_modes"] = ["manual_only"]
    CourseTemplateStore(tmp_path, PID).save_template(tpl)

    ctx_manual = ToolContext(project_id=PID, project_dir=tmp_path, permission_preset="auto_sandbox")
    denied_manual = pipeline.execute("search_tools", {"query": "sunlight"}, ctx_manual, call_id="c_manual")
    assert denied_manual["guard_decision"] == "deny"
    assert denied_manual["reason_code"] == "COURSE_POLICY_VIOLATION"
    assert denied_manual["status"] == "blocked"

    # Switch course policy to allow AI so preset matrix can be tested cleanly
    tpl_ai = build_default_course_template("AI 辅助课程")
    tpl_ai["allowed_ai_modes"] = ["manual_only", "deepseek_redacted"]
    CourseTemplateStore(tmp_path, PID).save_template(tpl_ai)

    # 3b. balanced preset
    ctx_bal = ToolContext(project_id=PID, project_dir=tmp_path, permission_preset="balanced")
    assert pipeline.evaluate_guards("search_tools", {"query": "far"}, ctx_bal)["decision"] == "approve"
    assert pipeline.evaluate_guards("save_s4_massing_study", {}, ctx_bal)["decision"] == "ask"
    assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "diff"}, ctx_bal)["decision"] == "approve"
    assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "commit"}, ctx_bal)["decision"] == "ask"
    assert pipeline.evaluate_guards("mock_paid_render", {}, ctx_bal)["decision"] == "ask"

    # 3c. read_only preset denies all write & paid tools
    ctx_ro = ToolContext(project_id=PID, project_dir=tmp_path, permission_preset="read_only")
    assert pipeline.evaluate_guards("search_tools", {"query": "far"}, ctx_ro)["decision"] == "approve"
    assert pipeline.evaluate_guards("save_s4_massing_study", {}, ctx_ro)["decision"] == "deny"
    assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "diff"}, ctx_ro)["decision"] == "approve"
    assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "commit"}, ctx_ro)["decision"] == "deny"
    assert pipeline.evaluate_guards("mock_paid_render", {}, ctx_ro)["decision"] == "deny"

    # 3d. auto_sandbox allows proposal_write, keeps external_write (stage11 commit) & paid_media as `ask`!
    ctx_sbx = ToolContext(project_id=PID, project_dir=tmp_path, permission_preset="auto_sandbox")
    assert pipeline.evaluate_guards("search_tools", {"query": "far"}, ctx_sbx)["decision"] == "approve"
    assert pipeline.evaluate_guards("save_s4_massing_study", {}, ctx_sbx)["decision"] == "approve"
    assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "diff"}, ctx_sbx)["decision"] == "approve"
    assert pipeline.evaluate_guards("stage11_phasing_sync", {"mode": "commit"}, ctx_sbx)["decision"] == "ask"
    assert pipeline.evaluate_guards("mock_paid_render", {}, ctx_sbx)["decision"] == "ask"


# ── 4. Post-Execute Hygiene (Overlay Extraction + Ring Stripping + 12k Cap) ──

def test_post_execute_hygiene_strips_overlay_rings_and_caps_llm_output(tmp_path):
    ring = [[104.08 + i * 0.0001, 30.66 + (i % 5) * 0.0001] for i in range(60)]
    ring.append(ring[0])
    big_overlay = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": {"layer": "sunlight_shadow", "parcel_id": "plot_101"},
        }],
    }

    def _noisy_handler(_ctx: ToolContext, _args: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "reason_code": "OK",
            "receipt_id": "rcpt_hygiene_01",
            "overlay_geojson": big_overlay,
            "huge_narrative": "A" * 20_000,
        }

    reg = ToolRegistry()
    reg.register_pack(_make_dummy_pack("pack_hygiene"))
    reg.register_tool(_make_dummy_tool("noisy_overlay_tool", pack_id="pack_hygiene", handler=_noisy_handler))
    pipeline = ToolExecutionPipeline(reg, max_llm_output_chars=MAX_LLM_TOOL_OUTPUT_CHARS)
    ctx = ToolContext(project_id=PID, project_dir=tmp_path, permission_preset="balanced")

    out = pipeline.execute("noisy_overlay_tool", {}, ctx, call_id="call_hygiene")
    assert out["status"] == "ok"
    assert out["receipt_id"] == "rcpt_hygiene_01"
    # Full overlay GeoJSON extracted into dedicated field for map SSE push
    assert out["overlay_geojson"]["type"] == "FeatureCollection"
    assert len(out["overlay_geojson"]["features"]) == 1
    assert out["overlay_summary"]["feature_count"] == 1
    assert "sunlight_shadow" in out["overlay_summary"]["layers"]
    # LLM-facing serialized content capped <= 12_000 chars and stripped of raw coordinate rings
    assert out["truncated"] is True
    assert len(out["llm_content"]) <= MAX_LLM_TOOL_OUTPUT_CHARS
    assert "104.0801" not in out["llm_content"]
    assert "rcpt_hygiene_01" in out["llm_content"]
    assert "overlay_summary" in out["llm_content"]


# ── 5. Catalog Verifier & Exact 4-Tool MCP Parity + Workspace Immutability ──

def test_verify_tool_catalog_37_tools_mcp_parity_and_workspace_immutability(tmp_path):
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L5A注册表不变性测试", city="成都", clone_default=False)
    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, '测试红线', 500000.0, 104.08, 30.66, 104.09, 30.67, ST_MakeEnvelope(104.08, 30.66, 104.09, 30.67));
    """)
    db.execute("CHECKPOINT")
    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)

    try:
        base_reg = build_default_registry(include_extensions=False)
        base_report = verify_tool_catalog(base_reg)
        assert base_report["ok"] is True, base_report["issues"]
        assert base_report["issues"] == []
        assert base_report["pack_count"] == 7
        assert base_report["tool_count"] == 37

        reg = build_default_registry(include_extensions=True)
        report = verify_tool_catalog(reg)
        assert report["ok"] is True, report["issues"]
        assert report["issues"] == []
        assert report["pack_count"] >= 7
        assert report["tool_count"] >= 37

        expected_mcp = sorted(t["name"] for t in MCP_READONLY_TOOLS)
        assert len(expected_mcp) == 4
        assert sorted(report["mcp_parity_tools"]) == expected_mcp

        # Execute read-only MCP parity tool via pipeline; workspace.duckdb must stay byte-identical
        pipeline = ToolExecutionPipeline(reg)
        ctx = ToolContext(
            project_id=PID,
            project_dir=folder,
            engine=engine,
            permission_preset="read_only",
        )
        res = pipeline.execute("get_authorized_project_meta", {"project_id": PID}, ctx, call_id="call_meta")
        assert res["status"] == "ok"
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()

    assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before


@pytest.mark.parametrize("explicit", [False, True])
def test_deadline_does_not_wait_for_handler_or_publish_late_writes(tmp_path, explicit):
    from threading import Event

    from desktop.backend.harness_core.tool_execution import begin_tool_commit
    from src.core.runtime_adapter import get_active_project_id

    entered, release, done = Event(), Event(), Event()
    committed = []

    def slow(ctx, args):
        assert get_active_project_id() == PID
        entered.set()
        try:
            release.wait(5)
            ctx.extra["state"]["old"] = False
            begin_tool_commit()
            committed.append(True)
        finally:
            done.set()

    reg = ToolRegistry()
    reg.register_pack(_make_dummy_pack())
    reg.register_tool(_make_dummy_tool("slow", handler=slow, risk_level="workspace_write"))
    pipeline = ToolExecutionPipeline(reg, default_timeout_s=2 if explicit else 0.12)
    ctx = ToolContext(project_id=PID, project_dir=tmp_path, extra={"skip_ledger_write": True, "state": {"old": True}})
    try:
        res = pipeline.execute("slow", {}, ctx, approved=True, timeout_s=0.12 if explicit else None)
        assert entered.is_set() and not done.is_set()
        assert res["reason_code"] == "TOOL_TIMEOUT"
        assert res["duration_ms"] < 1500
        assert pipeline.execute("slow", {}, ctx, approved=True)["reason_code"] == "TOOL_BUSY"
    finally:
        release.set()
        assert done.wait(2)
    assert not committed and ctx.extra["state"]["old"]


def test_cancel_running_call_and_distinguish_handler_timeout(tmp_path):
    from threading import Event, Thread

    from desktop.backend.harness_core.tool_execution import cancel_session_tools

    entered, release = Event(), Event()

    def slow(ctx, args):
        entered.set()
        release.wait(5)

    def api_timeout(ctx, args):
        raise TimeoutError("provider timeout")

    reg = ToolRegistry()
    reg.register_pack(_make_dummy_pack())
    reg.register_tool(_make_dummy_tool("slow", handler=slow))
    reg.register_tool(_make_dummy_tool("provider", handler=api_timeout))
    pipeline = ToolExecutionPipeline(reg)
    ctx = ToolContext(project_id=PID, project_dir=tmp_path, session_id="session1", extra={"skip_ledger_write": True})
    results = []
    waiter = Thread(target=lambda: results.append(pipeline.execute("slow", {}, ctx)))
    waiter.start()
    try:
        assert entered.wait(2)
        cancel_session_tools(PID, "session1")
        waiter.join(2)
        assert results[0]["reason_code"] == "TOOL_CANCELLED"
    finally:
        release.set()
        waiter.join(2)
    assert pipeline.execute("provider", {}, ctx)["reason_code"] == "TOOL_EXECUTION_ERROR"


def test_nested_workspace_guard(tmp_path):
    from desktop.backend.harness_core.tool_pipeline import readonly_workspace_guard
    ctx = ToolContext(project_id=PID, project_dir=tmp_path)
    tool = _make_dummy_tool("write", risk_level="workspace_write")
    for path in ("workspace.duckdb", "../outside"):
        result = readonly_workspace_guard(tool, {"layers": [{"output_path": path}]}, ctx, "workspace_write")
        assert result.decision == "deny"


def test_commit_in_progress_cannot_be_reported_cancelled(tmp_path):
    from threading import Event, Thread

    from desktop.backend.harness_core.tool_execution import begin_tool_commit, cancel_session_tools

    in_commit, release = Event(), Event()

    def committing_write(ctx, args):
        begin_tool_commit()
        in_commit.set()
        release.wait(5)
        return {"status": "ok", "reason_code": "OK", "receipt_id": "rcpt_committed"}

    reg = ToolRegistry()
    reg.register_pack(_make_dummy_pack())
    reg.register_tool(_make_dummy_tool("commit_write", handler=committing_write, risk_level="workspace_write"))
    pipeline = ToolExecutionPipeline(reg, default_timeout_s=2.0)
    ctx = ToolContext(project_id=PID, project_dir=tmp_path, session_id="s_commit", extra={"skip_ledger_write": True})
    results = []
    worker = Thread(target=lambda: results.append(pipeline.execute("commit_write", {}, ctx, approved=True)))
    worker.start()
    try:
        assert in_commit.wait(2)
        # Cancel after begin_tool_commit MUST NOT mark an already-committing write as cancelled
        cancel_session_tools(PID, "s_commit")
        release.set()
        worker.join(2)
    finally:
        release.set()
        worker.join(2)
    assert results and results[0]["status"] == "ok" and results[0]["receipt_id"] == "rcpt_committed"
