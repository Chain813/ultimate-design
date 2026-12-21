"""Offline tests for L4 Unified Multi-Model Gateway, Cost Ledger, Structured Logging, and Durable Orchestrator.

Covers:
  - Unified multi-model gateway (`deepseek`, `urbandraw_relay`, `ollama_local`, `auto`).
  - Course policy `manual_only` -> `403` (`COURSE_POLICY_VIOLATION`) and `local_only` -> `ollama_local`.
  - Bounded 1-retry JSON/format repair on malformed reply (`max_format_retries=1`).
  - Transport `TimeoutError` / `OSError` -> typed `ContractError` (`PROVIDER_TIMEOUT` / `PROVIDER_UNAVAILABLE`), never raw 500.
  - Persistent `llm_usage_ledger` token/cost/latency recording + structured JSON `logging` (`ultimateDESIGN.harness`).
  - Durable `Orchestrator` multi-stage run with `pause_after_step` -> fresh store instance ("restart") ->
    `POST /api/v1/harness-core/runs/{run_id}/resume` -> completes with trace spans, zero duplicate step execution,
    and automatic staleness detection when `FieldEvidenceStore.record_backfill` bumps `evidence_revision`.
  - Refactored S2/S4/S5/S6 LLM helpers all record usage into `llm_usage_ledger`.
"""
from __future__ import annotations

from hashlib import sha256
import json
import logging
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from desktop.backend import main as backend_main
from desktop.backend.harness_core.gateway import call_structured_llm, list_available_providers
from desktop.backend.harness_core.observability import UsageLedgerStore
from desktop.backend.harness_core.orchestrator import Orchestrator
from desktop.backend.harness_r0 import scope as r0_scope
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_s4.engine import propose_massing_params_with_deepseek
from desktop.backend.harness_s5.course_templates import CourseTemplateStore, build_default_course_template
from desktop.backend.harness_s5.negotiation import evaluate_negotiation_round, mediate_negotiation_with_deepseek
from desktop.backend.harness_s6.narrative_v5 import draft_narrative_with_deepseek
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.harness_sp2.evidence_loop import FieldEvidenceStore
from desktop.backend.harness_sp2.rules_engine import explain_rules_with_deepseek
from desktop.backend.harness_sp2.s2_quantitative import explain_diagnosis_with_deepseek
from desktop.backend.routers import urban_draw as ud_router
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l4_core_orch_site"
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


def _mock_openai_response(content_str: str, *, model: str = "deepseek-chat", inp: int = 120, out: int = 45, charge: str | None = None):
    raw = json.dumps({
        "model": model,
        "usage": {"prompt_tokens": inp, "completion_tokens": out, "total_tokens": inp + out},
        "choices": [{"message": {"content": content_str}, "finish_reason": "stop"}],
    }).encode("utf-8")

    class _Resp:
        status = 200

        def read(self, _n: int = -1) -> bytes:
            return raw

        def getheader(self, name: str, default=None):
            if name.lower() == "x-ud-charged-yuan":
                return charge
            return default

    return _Resp()


def _mock_ollama_response(content_str: str, *, inp: int = 80, out: int = 30):
    raw = json.dumps({
        "model": "qwen2.5:7b",
        "done": True,
        "prompt_eval_count": inp,
        "eval_count": out,
        "message": {"role": "assistant", "content": content_str},
    }).encode("utf-8")

    class _Resp:
        status = 200

        def read(self, _n: int = -1) -> bytes:
            return raw

        def getheader(self, _name: str, default=None):
            return default

    return _Resp()


# ── 1. Multi-Model Gateway: deepseek, urbandraw_relay, ollama_local, course policy ──

def test_gateway_supports_deepseek_relay_and_ollama_with_ledger_and_logging(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-gateway-key")
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("UD_OLLAMA_MODEL", "qwen2.5:7b")

    with caplog.at_level(logging.INFO, logger="ultimateDESIGN.harness"):
        # 1) DeepSeek direct
        with patch("http.client.HTTPSConnection") as https:
            https.return_value.getresponse.return_value = _mock_openai_response(
                json.dumps({"ok": True, "note": "ds"}), inp=200, out=50
            )
            r_ds = call_structured_llm(
                system_prompt="Return JSON",
                user_payload={"q": "ds"},
                skill_id="street_diagnosis",
                project_id=PID,
                folder=tmp_path,
                provider_mode="deepseek",
                opt_in=True,
                public_data=True,
                trace_id="tr_gw_multi",
            )
            assert r_ds["provider"] == "deepseek"
            assert r_ds["parsed"]["note"] == "ds"
            assert r_ds["usage"]["total_tokens"] == 250
            assert r_ds["estimated_cost_cny"] > 0

        # 2) UrbanDraw relay (reusing urban_draw session lock & active device token)
        monkeypatch.setattr(ud_router, "get_urban_draw_session", lambda: {"connected": True, "api_origin": "https://draw.239020.xyz"})
        monkeypatch.setattr(ud_router, "get_active_urban_draw_device_token", lambda _origin: "test-token")
        with patch("http.client.HTTPSConnection") as https:
            https.return_value.getresponse.return_value = _mock_openai_response(
                json.dumps({"ok": True, "note": "relay"}),
                model="deepseek-flash",
                inp=180,
                out=40,
                charge="0.0012",
            )
            r_relay = call_structured_llm(
                system_prompt="Return JSON",
                user_payload={"q": "relay"},
                skill_id="negotiation",
                project_id=PID,
                folder=tmp_path,
                provider_mode="urbandraw_relay",
                opt_in=True,
                public_data=True,
                trace_id="tr_gw_multi",
            )
            assert r_relay["provider"] == "urbandraw_relay"
            assert r_relay["parsed"]["note"] == "relay"
            assert r_relay["estimated_cost_cny"] == pytest.approx(0.0012, abs=1e-6)

        # 3) Local Ollama (zero external consent required when strictly local!)
        with patch("http.client.HTTPConnection") as http_conn:
            http_conn.return_value.getresponse.return_value = _mock_ollama_response(
                json.dumps({"ok": True, "note": "local"}), inp=90, out=35
            )
            r_local = call_structured_llm(
                system_prompt="Return JSON",
                user_payload={"q": "local"},
                skill_id="rules_check",
                project_id=PID,
                folder=tmp_path,
                provider_mode="ollama_local",
                opt_in=False,
                public_data=False,
                trace_id="tr_gw_multi",
            )
            assert r_local["provider"] == "ollama_local"
            assert r_local["parsed"]["note"] == "local"
            assert r_local["estimated_cost_cny"] == 0.0
            assert r_local["usage"]["total_tokens"] == 125

    # Verify persistent llm_usage_ledger records all 3 calls across all 3 providers
    summary = UsageLedgerStore(tmp_path, PID).summary()
    assert summary["total_calls"] == 3
    assert summary["ok_calls"] == 3
    assert summary["total_tokens"] == 250 + 220 + 125
    assert set(summary["by_provider"].keys()) == {"deepseek", "urbandraw_relay", "ollama_local"}
    assert summary["by_provider"]["ollama_local"]["estimated_cost_cny"] == 0.0

    # Verify structured JSON logs emitted on `ultimateDESIGN.harness`
    parsed_logs = []
    for rec in caplog.records:
        try:
            obj = json.loads(rec.getMessage())
            if obj.get("trace_id") == "tr_gw_multi":
                parsed_logs.append(obj)
        except Exception:
            continue
    assert len(parsed_logs) >= 3
    assert {e.get("provider") for e in parsed_logs if e.get("event") == "llm_call"} == {
        "deepseek", "urbandraw_relay", "ollama_local",
    }


def test_gateway_course_policy_manual_only_blocks_403_and_local_only_routes_ollama(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-policy-key")
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("UD_OLLAMA_MODEL", "qwen2.5:7b")

    # 1. manual_only course policy blocks ALL AI calls with StoreError(403, COURSE_POLICY_VIOLATION)
    tpl = build_default_course_template("手工作业课程")
    tpl["allowed_ai_modes"] = ["manual_only"]
    CourseTemplateStore(tmp_path, PID).save_template(tpl)

    prov_info = list_available_providers(folder=tmp_path, project_id=PID)
    assert prov_info["course_policy_active"] is True
    assert prov_info["auto_resolved_provider"] is None
    assert prov_info["auto_blocked_reason"] == "COURSE_POLICY_VIOLATION"

    with pytest.raises(StoreError) as exc_info:
        call_structured_llm(
            system_prompt="Return JSON",
            user_payload={"q": "x"},
            skill_id="street_diagnosis",
            project_id=PID,
            folder=tmp_path,
            provider_mode="auto",
            opt_in=True,
            public_data=True,
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "COURSE_POLICY_VIOLATION"

    # 2. local_only course policy blocks remote deepseek with 403, and auto-routes to ollama_local
    tpl_local = build_default_course_template("本地模型课程")
    tpl_local["allowed_ai_modes"] = ["local_only"]
    CourseTemplateStore(tmp_path, PID).save_template(tpl_local)

    with pytest.raises(StoreError) as exc_remote:
        call_structured_llm(
            system_prompt="Return JSON",
            user_payload={"q": "x"},
            skill_id="street_diagnosis",
            project_id=PID,
            folder=tmp_path,
            provider_mode="deepseek",
            opt_in=True,
            public_data=True,
        )
    assert exc_remote.value.status_code == 403

    with patch("http.client.HTTPConnection") as http_conn:
        http_conn.return_value.getresponse.return_value = _mock_ollama_response(json.dumps({"ok": True}))
        out = call_structured_llm(
            system_prompt="Return JSON",
            user_payload={"q": "auto_local"},
            skill_id="street_diagnosis",
            project_id=PID,
            folder=tmp_path,
            provider_mode="auto",
        )
        assert out["provider"] == "ollama_local"


def test_gateway_bounded_one_retry_format_repair_and_timeout_contract_error(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-retry-key")

    # 1. Malformed JSON on attempt 1 -> repaired valid JSON on attempt 2 (retries_used == 1)
    with caplog.at_level(logging.WARNING, logger="ultimateDESIGN.harness"):
        with patch("http.client.HTTPSConnection") as https:
            https.return_value.getresponse.side_effect = [
                _mock_openai_response("```json {not valid json", inp=100, out=20),
                _mock_openai_response(json.dumps({"repaired": True}), inp=110, out=25),
            ]
            res = call_structured_llm(
                system_prompt="Return JSON",
                user_payload={"x": 1},
                skill_id="narrative_v5",
                project_id=PID,
                folder=tmp_path,
                provider_mode="deepseek",
                opt_in=True,
                public_data=True,
                max_format_retries=1,
            )
            assert res["parsed"] == {"repaired": True}
            assert res["retries_used"] == 1
            assert https.return_value.request.call_count == 2
            # Tokens aggregated across both attempts
            assert res["usage"]["input_tokens"] == 210
            assert res["usage"]["output_tokens"] == 45
            assert any("llm_format_retry" in r.getMessage() for r in caplog.records)

    # 2. Malformed JSON on both attempts -> bounded at 2 calls total, raises ContractError("INVALID_JSON")
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.side_effect = [
            _mock_openai_response("not-json-1"),
            _mock_openai_response("not-json-2"),
        ]
        with pytest.raises(ContractError) as exc_bad:
            call_structured_llm(
                system_prompt="Return JSON",
                user_payload={"x": 2},
                skill_id="narrative_v5",
                project_id=PID,
                folder=tmp_path,
                provider_mode="deepseek",
                opt_in=True,
                public_data=True,
                max_format_retries=1,
            )
        assert exc_bad.value.code == "INVALID_JSON"
        assert https.return_value.request.call_count == 2

    # 3. Transport TimeoutError -> typed ContractError("PROVIDER_TIMEOUT"), never retried, never raw 500
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.request.side_effect = TimeoutError("socket timed out")
        with pytest.raises(ContractError) as exc_to:
            call_structured_llm(
                system_prompt="Return JSON",
                user_payload={"x": 3},
                skill_id="street_diagnosis",
                project_id=PID,
                folder=tmp_path,
                provider_mode="deepseek",
                opt_in=True,
                public_data=True,
                max_format_retries=1,
            )
        assert exc_to.value.code == "PROVIDER_TIMEOUT"
        assert https.return_value.request.call_count == 1

    # Ledger recorded both success and error calls cleanly
    summary = UsageLedgerStore(tmp_path, PID).summary()
    assert summary["ok_calls"] == 1
    assert summary["error_calls"] == 2
    err_codes = {c["error_code"] for c in summary["recent_calls"] if c["error_code"]}
    assert {"INVALID_JSON", "PROVIDER_TIMEOUT"} <= err_codes


# ── 2. Refactored S2 / S4 / S5 / S6 LLM Helpers Record into llm_usage_ledger ──

def test_refactored_s2_s4_s5_s6_helpers_all_record_into_usage_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-helpers-key")

    # S2 quantitative diagnosis commentary
    s2_receipt = {
        "status": "ok",
        "reason_code": "OK",
        "roads": [{"feature_ref": "road_a", "status": "ok", "reason_code": "PRIORITY_CHECK", "priority": True}],
        "plot_diagnostics": [{"feature_ref": "plot_a", "status": "ok", "reason_code": "HIGH_MPI_REVIEW", "priority": True}],
    }
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_openai_response(
            json.dumps({"summary": "建议优先踏勘高可达街段并核对步行环境。", "cited_feature_refs": ["road_1"], "cited_clause_ids": []}),
            inp=110, out=30,
        )
        out_s2 = explain_diagnosis_with_deepseek(s2_receipt, opt_in=True, public_data=True, folder=tmp_path, project_id=PID)
        assert out_s2["cited_feature_refs"] == ["road_a"]

    # S2 rules commentary
    rules_check = {
        "skill_id": "massing_study",
        "rule_results": [{"rule_id": "R_PLAN_HEIGHT", "category": "regulatory_control", "status": "blocked", "reason_code": "THRESHOLD_EXCEEDED"}],
        "retrieved_clauses": [{"clause_id": "rag_1", "origin_type": "rag_kb", "source": "GB 50180"}],
    }
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_openai_response(
            json.dumps({"summary": "建议复核控规高度与风貌协调退让关系。", "cited_rule_ids": ["R_PLAN_HEIGHT"], "cited_clause_ids": ["rag_1"]}),
            inp=120, out=32,
        )
        out_rules = explain_rules_with_deepseek(rules_check, opt_in=True, public_data=True, folder=tmp_path, project_id=PID)
        assert out_rules["cited_rule_ids"] == ["R_PLAN_HEIGHT"]

    # S4 massing proposal
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_openai_response(
            json.dumps({
                "variant_a": {
                    "layout_type": "courtyard", "orientation_deg": 0, "setback_m": 6.0, "podium_floors": 0,
                    "main_floors": 4, "stepped_high_floors": 5, "floor_height_m": 3.5, "coverage_target_pct": 28.0,
                    "green_open_ratio_pct": 36.0,
                    "program_mix": {"residential_pct": 50, "commercial_pct": 30, "public_service_pct": 20},
                    "rationale": "围合院落组织公共绿院。",
                },
                "variant_b": {
                    "layout_type": "row_bars", "orientation_deg": 0, "setback_m": 6.0, "podium_floors": 0,
                    "main_floors": 4, "stepped_high_floors": 5, "floor_height_m": 3.5, "coverage_target_pct": 25.0,
                    "green_open_ratio_pct": 40.0,
                    "program_mix": {"residential_pct": 60, "commercial_pct": 20, "public_service_pct": 20},
                    "rationale": "南北向条式改善通风采光。",
                },
            }),
            inp=160, out=95,
        )
        out_s4 = propose_massing_params_with_deepseek(PARCEL_RECT, {"max_height_m": 24.0}, opt_in=True, public_data=True, folder=tmp_path, project_id=PID)
        assert out_s4["zero_coordinates_verified"] is True

    # S5 negotiation mediation
    demands = [{
        "demand_id": "dem_1", "stakeholder_group": "heritage_expert", "stakeholder_label": "文保专家",
        "target_stable_uid": "bldg_01", "priority": "must", "intent": "preserve", "summary": "保留历史建筑",
    }]
    neg_round = evaluate_negotiation_round(
        demands,
        [{"action_ref": "a1", "target_stable_uid": "bldg_01", "op": "discuss_removal"}],
        [{"action_ref": "b1", "target_stable_uid": "bldg_01", "op": "repair"}],
    )
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_openai_response(
            json.dumps({"summary": "建议采纳修缮方案并回应文保核心诉求。", "cited_demand_ids": ["dem_1"], "cited_clause_ids": ["act_1"]}),
            inp=130, out=35,
        )
        out_s5 = mediate_negotiation_with_deepseek(neg_round, opt_in=True, public_data=True, folder=tmp_path, project_id=PID)
        assert out_s5["cited_demand_ids"] == ["dem_1"]

    # S6 Verifier-5 narrative draft
    with patch("http.client.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = _mock_openai_response(
            json.dumps({"template": "本方案容积率为 {{far_a}}，拆除占比为 {{demolition_a_pct}}。"}),
            inp=100, out=28,
        )
        out_s6 = draft_narrative_with_deepseek(
            {"far_a": 1.65, "demolition_a_pct": None},
            units={"demolition_a_pct": "%"},
            project_id=PID,
            folder=tmp_path,
            opt_in=True,
            public_data=True,
        )
        assert "1.65" in out_s6["rendered_body"]
        assert "数据不足" in out_s6["rendered_body"]

    # Verify ALL 5 helper calls persisted into `llm_usage_ledger`!
    summary = UsageLedgerStore(tmp_path, PID).summary()
    assert summary["total_calls"] == 5
    assert summary["ok_calls"] == 5
    assert summary["total_tokens"] == (140 + 152 + 255 + 165 + 128)
    assert {"street_diagnosis", "massing_study", "negotiation", "narrative_v5"} <= set(summary["by_skill"].keys())


# ── 3. Durable Orchestrator: Pause -> Fresh Store Restart -> Resume -> Zero Dupes -> Staleness ──

def test_durable_orchestrator_pause_resume_restart_staleness_and_http_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))

    # Patch runtime_adapter._ACTIVE_PROJECT_ID BEFORE engine.switch_project(PID) so monkeypatch
    # captures and restores the original active project ID (preventing cross-test 409 pollution)!
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: backend_main._spatial_warmup_done.set())

    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L4编排断点续跑测试工程", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L4红线', 500000.0, 104.080, 30.665, 104.090, 30.675, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675));
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (101, '核心地块', 11000.0, 104.0820, 30.6690, 104.0832, 30.6699, ST_MakeEnvelope(104.0820, 30.6690, 104.0832, 30.6699));
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 4.0, 14.0, FALSE, 'normal', '', '', 300.0, 104.0821, 30.6691, 104.0824, 30.6693, ST_MakeEnvelope(104.0821, 30.6691, 104.0824, 30.6693));
    """)
    db.execute("CHECKPOINT")
    ws_path = folder / "workspace.duckdb"

    app = backend_main.create_app()
    executed_steps: list[str] = []
    orig_run_step = Orchestrator._run_step

    def _spy_run_step(self, *args, **kwargs):
        executed_steps.append(str(kwargs.get("skill_id")))
        return orig_run_step(self, *args, **kwargs)

    try:
        with patch.object(Orchestrator, "_run_step", _spy_run_step), \
                patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
            with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
                # Wait for async startup spatial warmup thread to finish before snapshotting raw workspace.duckdb
                backend_main._spatial_warmup_done.wait(10.0)
                engine._connections.pop(PID).close()
                ws_raw_before = sha256(ws_path.read_bytes()).hexdigest()
                engine._get_connection(PID)

                # 1. Inspect providers & pipelines
                prov_res = client.get("/api/v1/harness-core/providers", params={"project_id": PID})
                assert prov_res.status_code == 200, prov_res.text
                assert len(prov_res.json()["providers"]) == 3

                pipe_res = client.get("/api/v1/harness-core/pipelines", params={"project_id": PID})
                assert pipe_res.status_code == 200, pipe_res.text
                pids = {p["pipeline_id"] for p in pipe_res.json()["pipelines"]}
                assert {"urban_renewal_full", "parcel_massing_compliance", "rural_village_plan"} <= pids

                # 2. Start custom 3-step run pausing after step 1 (executes step 0 only, pauses at step_index=1)
                start_res = client.post("/api/v1/harness-core/runs", json={
                    "project_id": PID,
                    "pipeline_id": "custom",
                    "steps": ["s4_massing", "sp2_rules", "s6_narrative"],
                    "title": "L4断点续跑验证",
                    "provider_mode": "auto",
                    "pause_after_step": 1,
                    "config": {
                        "parcel_geojson": PARCEL_RECT,
                        "conditions": {"max_far": 2.0, "max_height_m": 24.0, "min_setback_m": 6.0},
                    },
                })
                assert start_res.status_code == 200, start_res.text
                paused = start_res.json()
                run_id = paused["run_id"]
                assert paused["status"] == "paused"
                assert paused["step_index"] == 1
                assert paused["total_steps"] == 3
                assert paused["steps"][0]["status"] == "ok"
                assert paused["steps"][1]["status"] == "pending"
                assert paused["steps"][2]["status"] == "pending"
                assert paused["stale"] is False
                assert executed_steps == ["s4_massing"]

                # 3. Simulate process restart: instantiate a brand-new Orchestrator against same DuckDB folder
                fresh_orch = Orchestrator(folder, PID, engine=engine)
                loaded = fresh_orch.get_run(run_id)
                assert loaded["status"] == "paused"
                assert loaded["step_index"] == 1

                # 4. Resume via HTTP endpoint -> executes ONLY remaining steps [1, 2], ZERO duplicate step 0!
                resumed_res = client.post(f"/api/v1/harness-core/runs/{run_id}/resume", json={"project_id": PID})
                assert resumed_res.status_code == 200, resumed_res.text
                completed = resumed_res.json()
                assert completed["status"] == "completed"
                assert completed["step_index"] == 3
                assert executed_steps == ["s4_massing", "sp2_rules", "s6_narrative"]
                ev_types = {e["event_type"] for e in completed["trace_events"]}
                assert {"run_created", "step_completed", "run_paused", "run_resumed", "run_completed"} <= ev_types

                # Resuming an already completed run returns 409 RUN_ALREADY_TERMINAL
                again = client.post(f"/api/v1/harness-core/runs/{run_id}/resume", json={"project_id": PID})
                assert again.status_code == 409

                # 5. Field evidence backfill bumps evidence_revision -> run automatically becomes stale!
                FieldEvidenceStore(folder, PID).record_backfill(
                    target_ref="plot_101",
                    verification_status="field_verified",
                    notes="现场核查发现北侧存在保留树木，需重新核验方案。",
                )
                after_ev = client.get(f"/api/v1/harness-core/runs/{run_id}", params={"project_id": PID})
                assert after_ev.status_code == 200, after_ev.text
                stale_view = after_ev.json()
                assert stale_view["stale"] is True
                assert "FIELD_EVIDENCE_UPDATED" in stale_view["stale_reasons"]
                assert stale_view["current_evidence_revision"] > stale_view["evidence_revision"]

                # 6. Start a paused run and cancel it cleanly
                c_start = client.post("/api/v1/harness-core/runs", json={
                    "project_id": PID,
                    "pipeline_id": "custom",
                    "steps": ["sp2_rules", "s6_narrative"],
                    "pause_after_step": 0,
                })
                assert c_start.status_code == 200
                cid = c_start.json()["run_id"]
                c_res = client.post(f"/api/v1/harness-core/runs/{cid}/cancel", json={"project_id": PID})
                assert c_res.status_code == 200 and c_res.json()["status"] == "cancelled"

                # 7. Ledger endpoint returns events & summary cleanly
                led_res = client.get("/api/v1/harness-core/ledger", params={"project_id": PID})
                assert led_res.status_code == 200, led_res.text
                assert len(led_res.json()["recent_events"]) >= 5

                # Prove 0-byte change to workspace.duckdb across all orchestrator operations!
                engine._connections.pop(PID).close()
                assert sha256(ws_path.read_bytes()).hexdigest() == ws_raw_before
                engine._get_connection(PID)
    finally:
        c = engine._connections.pop(PID, None)
        if c is not None:
            c.close()


def test_rural_village_pipeline_propagates_farmland_deficit_to_sp2_rules_and_three_lines_config_parcel(tmp_path):
    """Regression for #61/#62: rural_village_plan auto-wires rules_skill_id='rural_village',
    farmland_balance_net_m2 (-300 m2 -> R_RURAL_FARMLAND_BALANCE blocked), and three_lines config.parcel_geojson."""
    orch = Orchestrator(tmp_path, PID)
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
        run = orch.start_run(
            pipeline_id="rural_village_plan",
            title="村庄规划占补平衡回归",
            config={
                "parcel_geojson": PARCEL_RECT,
                "three_lines": {"redline_layers": {}},
                "rural_village": {
                    "village_name": "占补赤字测试村",
                    "village_category": "jiju_tisheng",
                    "homesteads": [{
                        "homestead_id": "hs_1",
                        "household_id": "hh_1",
                        "footprint_m2": 140.0,
                        "floors": 2,
                        "height_m": 7.5,
                    }],
                    "occupied_farmland_m2": 800.0,
                    "supplemented_farmland_m2": 500.0,
                    "occupied_permanent_farmland_m2": 0.0,
                },
            },
        )
    assert run["status"] == "completed"
    steps_by_skill = {s["skill_id"]: s for s in run["steps"]}

    # 1. three_lines MUST pick up config["parcel_geojson"] (NOT NO_PARCELS_FOR_THREE_LINES)
    tl_step = steps_by_skill["three_lines"]
    assert tl_step["reason_code"] != "NO_PARCELS_FOR_THREE_LINES"
    assert tl_step["output"]["parcel_count"] == 1
    assert tl_step["status"] == "insufficient_data"  # missing statutory redline layers

    # 2. rural_village blocks on -300 m2 farmland balance deficit
    rv_step = steps_by_skill["rural_village"]
    assert rv_step["status"] == "blocked"
    assert rv_step["output"]["farmland_balance"]["net_balance_m2"] == pytest.approx(-300.0, abs=0.1)

    # 3. sp2_rules auto-infers skill_id="rural_village" and flags R_RURAL_FARMLAND_BALANCE as blocked (never insufficient_data!)
    rules_step = steps_by_skill["sp2_rules"]
    assert rules_step["status"] == "blocked"
    by_rule = {r["rule_id"]: r for r in (rules_step["output"].get("rule_results") or [])}
    assert "R_RURAL_FARMLAND_BALANCE" in by_rule
    assert by_rule["R_RURAL_FARMLAND_BALANCE"]["status"] == "blocked"
    assert by_rule["R_RURAL_FARMLAND_BALANCE"]["measured_value"] == pytest.approx(-300.0, abs=0.1)
    assert "R_RURAL_HOMESTEAD_CAP" in by_rule
    assert by_rule["R_RURAL_HOMESTEAD_CAP"]["status"] == "ok"

