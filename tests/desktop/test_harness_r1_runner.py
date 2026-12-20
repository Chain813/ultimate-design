"""R1 orchestration tests use private service doubles; no model, disk or network writes."""
from copy import deepcopy
import json
from unittest.mock import patch

import pytest

from desktop.backend.harness_r1.runner import (
    DeepSeekR1Provider, DeterministicProvider, Limits, LocalOllamaProvider, ReadPlugin, ScriptedProvider, run_task,
)
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.provider import ConfiguredProvider


SNAP = dict(project_id="private-scope-1", project_version=1, boundary_revision="br_1",
            input_digest="dg_1", rule_set_id="test1")
ROWS = [dict(ref=f"x{i}", mode="reuse" if i < 4 else "new", eligible=i in (1, 2, 4, 5),
             reason_code="OK", geometry="secret123", address="Main St") for i in range(6)]


def cmd(name, **args):
    return {"tool": name, "args": args}


def stage(variant, ref):
    return cmd("stage_candidate", variant=variant, candidate_ref=ref)


def evaluate(variant):
    return cmd("evaluate", variant=variant)


INV = cmd("inventory")
P1 = cmd("evidence_page", kind="candidates", offset=0, limit=4)
P2 = cmd("evidence_page", kind="candidates", offset=4, limit=4)
TRACE = [INV, P1, P2, stage("A", "x1"), evaluate("A"), stage("B", "x4"), evaluate("B"), cmd("compare")]


class Session:
    def __init__(self):
        self.current = deepcopy(SNAP)
        self.calls = []
        self.rows = deepcopy(ROWS)
        self.candidates = {}
        self.terminated = False
        self.fail_once = None
        self.events = []
        self.services = {k: self.service(k) for k in ("inventory", "evidence_page", "stage_candidate", "evaluate", "compare")}

    def service(self, name):
        def handler(args):
            self.calls.append((name, deepcopy(args)))
            if self.fail_once == name:
                self.fail_once = None
                return {"status": "blocked", "reason_code": "OVERLAP"}
            reply = {"status": "ok", "reason_code": "OK"}
            if name == "inventory":
                reply.update(counts={"roads": 50_000, "candidates": len(self.rows)}, gaps=["MISSING_POPULATION"])
            elif name == "evidence_page":
                start = args["offset"]
                end = start + args["limit"]
                reply.update(kind=args["kind"], items=self.rows[start:end], offset=start, total=len(self.rows),
                             next_offset=end if end < len(self.rows) else None, has_more=end < len(self.rows))
            elif name == "stage_candidate":
                self.candidates[args["variant"]] = args["candidate_ref"]
                reply.update(features={"geometry": "secret555"})
            elif name == "evaluate":
                reply.update(metrics=self.metrics(args["variant"]))
            elif name == "compare":
                reply.update(comparable=True, alternatives={v: self.metrics(v) for v in self.candidates})
            return reply
        return handler

    def metrics(self, variant):
        ref = self.candidates[variant]
        mode = next(row["mode"] for row in self.rows if row["ref"] == ref)
        return {"status": "ok", "candidate_ref": ref, "mode": mode,
                "coverage": {"covered": 34, "total": 56, "people": None},
                "origins": [{"ref": "secret555", "distance_m": 333.23}]}

    def run(self, trace=None, **kwargs):
        context = dict(snapshot=SNAP, provider=ScriptedProvider(TRACE if trace is None else trace),
                       services=self.services, current_snapshot=lambda: self.current, cancelled=lambda: self.terminated,
                       on_event=self.events.append, goal="Improve walking / retain open space")
        return run_task(**{**context, **kwargs})


def test_scripted_loop_records_coverage_but_never_reports_model_use():
    s = Session()
    out = s.run()
    assert out["status"] == "ok" and out["result"]["comparable"] and s.candidates == {"A": "x1", "B": "x4"}
    assert out["request_count"] == 0 and out["mode"] == "scripted" and out["decision_count"] == len(TRACE)
    assert [e["tool"] for e in s.events] == [t["tool"] for t in TRACE]
    assert len(s.events) == len(out["events"]) and s.events == out["events"]
    assert all(len(e["request_digest"]) == len(e["result_digest"]) == 64 for e in s.events)
    assert "secret" not in json.dumps(s.events) and "private-scope" not in json.dumps(s.events)


def test_deterministic_runs_without_model_and_finds_real_later_candidate():
    s = Session()
    s.rows[4:4] = [{**ROWS[0], "ref": f"other{i}"} for i in range(160)]
    out = s.run(provider=DeterministicProvider())
    assert out["status"] == "ok" and s.candidates == {"A": "x1", "B": "x4"}
    assert sum(name == "evidence_page" for name, _ in s.calls) >= 4
    assert out["mode"] == "local_rules" and out["request_count"] == 0


def test_no_alternative_is_not_a_spatial_success():
    s = Session()
    s.rows = s.rows[:4]
    out = s.run(provider=DeterministicProvider())
    assert out["status"] == "insufficient_data" and not out["result"]
    assert not s.candidates


@pytest.mark.parametrize("trace", [
    [cmd("adopt")], [cmd("arbitrary_tool")], [cmd("inventory", project_id="other")],
    [cmd("inventory", command="no")], [cmd("inventory") | {"status": "ok"}],
    [INV, cmd("evidence_page", kind="candidates", offset=True, limit=5)],
    [INV, cmd("evidence_page", kind="candidates", offset=0, limit=10001)],
    [INV, cmd("evidence_page", kind="source_paths", offset=0, limit=1)],
    [INV, P1, stage("A", "x5")], [INV, P1, stage("A", "x0")],
    [INV, P1, stage("A", "x1") | {"raw_geometry": []}], [INV, P1, evaluate("A")],
    TRACE[:4] + [TRACE[3]], TRACE[:4] + [stage("B", "x1")], TRACE[:4] + [stage("B", "x2")],
    TRACE[:6] + [cmd("compare")], TRACE[:7] + [stage("A", "x2"), cmd("compare")],
    [INV, P1, P1], [INV, cmd("compare")], [cmd("compare")],
    ['{"tool":"inventory","tool":"stage_candidate","args":{}}'], ["not-json"], [None],
])
def test_no_guessing_side_effects_or_evidence(trace):
    s = Session()
    out = s.run(trace)
    assert out["status"] != "ok" and out["result"] is None
    assert all(name != "compare" for name, _ in s.calls)
    assert sum(name == "stage_candidate" and args["candidate_ref"] == "x1" for name, args in s.calls) <= 1


def test_repair_blocked_geometry_requires_new_result():
    for failure in ("evaluate", "stage_candidate"):
        s = Session()
        s.fail_once = failure
        index = 5 if failure == "evaluate" else 4
        out = s.run(TRACE[:index] + [stage("A", "x2"), evaluate("A")] + TRACE[5:])
        assert out["status"] == "ok" and s.candidates["A"] == "x2"
        assert any(row["reason_code"] == "OVERLAP" for row in s.events)
        s = Session()
        s.fail_once = failure
        assert s.run(provider=DeterministicProvider())["status"] == "ok" and s.candidates["A"] == "x2"


def test_no_stale_outputs_or_mid_run_cancellation():
    for status in ("cancelled", "stale"):
        s = Session()
        def compare(args):
            if status == "stale":
                s.current["project_version"] += 1
            else:
                s.terminated = True
            return {"status": "ok", "comparable": True, "alternatives": {"A": {}, "B": {}}}
        s.services["compare"] = compare
        out = s.run()
        assert out["status"] == status and out["result"] is None
        assert s.run()["status"] == status


def test_stale_even_if_data_changes_during_provider():
    s = Session()
    def answer(prompt):
        s.current["input_digest"] = "x"
        return INV
    with patch.object(ScriptedProvider, "next_call", side_effect=answer):
        out = s.run()
    assert out["status"] == "stale" and not s.calls


def test_cancel_budget_limits_no_false_success():
    s = Session()
    assert s.run(limits=Limits(max_steps=1))["status"] == "exhausted" and len(s.calls) == 1
    s = Session()
    assert s.run(limits=Limits(max_items=4))["status"] == "exhausted" and len(s.calls) == 2
    s = Session()
    s.fail_once = "evaluate"
    assert s.run(limits=Limits(max_repairs=0))["status"] != "ok"
    for bad in (0, -3, True, 10**9):
        with pytest.raises(ValueError):
            Limits(max_steps=bad)


def test_missing_or_blocked_service_is_not_success():
    for bad in ({}, {"status": "ok", "comparable": False}, {"status": "insufficient_data", "reason_code": "GAP"}):
        s = Session()
        s.services["compare"] = lambda _: bad
        out = s.run()
        assert out["status"] != "ok" and not out["result"]
    s = Session()
    s.services["inventory"] = lambda _: {"status": "insufficient_data", "reason_code": "NO_DATA"}
    assert s.run()["reason_code"] == "NO_DATA"


def test_offline_ollama_validated_adapter_never_autofalls_back():
    s = Session()
    with patch("desktop.backend.harness_r1.runner.ConfiguredProvider._settings", return_value=("127.0.0.1", "local:1")):
        with pytest.raises(ContractError):
            LocalOllamaProvider.from_settings()
        provider = LocalOllamaProvider.from_settings(local_opt_in=True)
        with patch.object(LocalOllamaProvider, "next_call", side_effect=TimeoutError("private-path")):
            out = s.run(provider=provider)
        assert out["status"] == "failed" and out["request_count"] == 1 and not s.calls
        assert "private-path" not in json.dumps(out)


def test_optional_read_plugin_only_after_scope_binding():
    s = Session()
    calls = []
    plug = ReadPlugin("inspect_gaps", SNAP, lambda args: calls.append(args) or {"status":"ok","counts":{"gaps":3}})
    out = s.run([INV, cmd("inspect_gaps")] + TRACE[1:], plugins=[plug])
    assert out["status"] == "ok" and calls == [{}]
    out = s.run([INV, cmd("inspect_gaps", path="private")], plugins=[plug])
    assert out["status"] != "ok" and calls == [{}]
    wrong = ReadPlugin("inspect_gaps", {**SNAP, "project_version": 2}, lambda _: {})
    assert s.run(plugins=[wrong])["status"] == "stale"


def test_local_provider_send_only_bounded_typed_facts():
    s = Session()
    s.rows[4].update(coverage=dict(total=10, covered=8, unknown=1, basis="origins"), proposed_walk_m=63.8)
    trace = iter(TRACE[:3] + [stage("A", "site_1"), evaluate("A"), stage("B", "site_3"),
                              evaluate("B"), cmd("compare")])
    prompts = []
    def transport(path, payload):
        if path == "/api/show":
            return {"details": {"local": True}}
        assert path == "/api/chat"
        prompts.append(json.loads(payload["messages"][1]["content"]))
        return {"done": True, "message": {"content": json.dumps(next(trace))}}
    with patch.object(ConfiguredProvider, "_settings", return_value=("127.0.0.1", "local:1")):
        with patch.object(ConfiguredProvider, "_post", side_effect=transport):
            out = s.run(provider=LocalOllamaProvider.from_settings(local_opt_in=True))
    assert out["status"] == "ok" and out["request_count"] == len(prompts) == len(TRACE)
    assert out["mode"] == "configured_local" and out["model"] == "local:1"
    option = next(x for x in prompts[5]["options"] if x["ref"] == "site_3")
    assert option["coverage"]["basis"] == "origins" and option["coverage"]["unknown"] == 1
    assert option["proposed_walk_m"] == 63.8
    assert s.candidates == {"A": "x1", "B": "x4"} and prompts[-1]["checked"]["A"]["metrics"]["coverage"]["covered"] == 34
    assert not any(x in json.dumps(prompts) for x in ("x1", "x4", "secret", "Main St", "private-scope"))


def test_local_rejects_hosted_descriptor_and_changed_settings():
    with patch.object(ConfiguredProvider, "_settings", return_value=("127.0.0.1", "local:1")):
        p = LocalOllamaProvider.from_settings(local_opt_in=True)
        with patch.object(ConfiguredProvider, "_post", return_value={"remote_model": "remote"}) as post:
            assert Session().run(provider=p)["reason_code"] == "LOCAL_MODEL_REQUIRED"
            assert post.call_count == 1
    with patch.object(ConfiguredProvider, "_settings", return_value=("127.0.0.1", "other:1")):
        assert Session().run(provider=p)["reason_code"] == "LOCAL_PROFILE_CHANGED"


def test_real_local_request_limit_before_dispatch():
    with patch.object(ConfiguredProvider, "_settings", return_value=("127.0.0.1", "local:1")):
        p = LocalOllamaProvider.from_settings(local_opt_in=True)
        with patch.object(LocalOllamaProvider, "next_call", side_effect=TRACE) as ask:
            out = Session().run(provider=p, limits=Limits(max_requests=2))
            assert out["reason_code"] == "REQUEST_LIMIT" and ask.call_count == out["request_count"] == 2


def test_large_window_accounts_for_every_row_and_omitted_detail():
    s = Session()
    s.rows = [dict(ref=f"ref{i}", mode="new", eligible=i >= 30,
                   reason_code="excluded" if i < 30 else "ok") for i in range(256)]
    prompts = []
    steps = iter([INV, cmd("evidence_page", kind="candidates", offset=0, limit=256),
                  cmd("evidence_page", kind="edges", offset=0, limit=256), cmd("compare")])
    def ask(prompt):
        prompts.append(prompt)
        return next(steps)
    with patch.object(ScriptedProvider, "next_call", side_effect=ask):
        out = s.run()
    assert out["evidence_count"] == 512 and out["evidence_detail_count"] == 40
    for prompt in prompts[-2:]:
        page = prompt["last"]
        assert page["omitted_count"] == 236 and len(page["items"]) == 20
        assert page["by_reason"] == {"excluded": 30, "ok": 226} and page["eligible_count"] == 226
    assert out["events"][1]["detail_count"] == 20 and out["events"][1]["count"] == 256


def test_exact_budget_exhaustion_and_hidden_alias():
    s = Session()
    assert s.run(provider=DeterministicProvider(), limits=Limits(max_items=4))["reason_code"] == "EVIDENCE_LIMIT"
    s = Session()
    s.rows = [dict(ref=f"ref{i}", mode="new", eligible=True, reason_code="ok") for i in range(26)]
    with patch.object(ConfiguredProvider, "_settings", return_value=("127.0.0.1", "local:1")):
        p = LocalOllamaProvider.from_settings(local_opt_in=True)
        steps = [INV, cmd("evidence_page", kind="candidates", offset=0, limit=26), stage("A", "site_26")]
        with patch.object(LocalOllamaProvider, "next_call", side_effect=steps):
            out = s.run(provider=p)
    assert out["reason_code"] == "UNSEEN_OR_INELIGIBLE_CANDIDATE" and not s.candidates


def test_no_stale_or_swapped_metrics():
    s = Session()
    s.services["compare"] = lambda _: {"status": "ok", "comparable": True,
                                          "alternatives": {"A": s.metrics("B"), "B": s.metrics("A")}}
    assert s.run()["status"] != "ok"
    s = Session()
    s.services["evaluate"] = lambda _: {"status": "ok", "metrics": {"candidate_ref": "forged"}}
    assert s.run()["status"] != "ok"


def test_deepseek_r1_adapter_consent_aliasing_budget_and_usage(monkeypatch):
    monkeypatch.setattr("src.config.user_settings._load_raw_user_settings", lambda: {})
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert DeepSeekR1Provider.readiness()["ready"] is False

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-dummy-deepseek-r1-test-0001")
    ready = DeepSeekR1Provider.readiness()
    assert ready["ready"] is True and ready["model"] == "deepseek-chat"
    with pytest.raises(ContractError):
        DeepSeekR1Provider.from_settings(opt_in=True, public_data=False)

    s = Session()
    s.rows[4].update(coverage=dict(total=10, covered=8, unknown=1, basis="origins"), proposed_walk_m=63.8)
    trace = iter(TRACE[:3] + [stage("A", "site_1"), evaluate("A"), stage("B", "site_3"),
                              evaluate("B"), cmd("compare")])
    prompts = []

    with patch("http.client.HTTPSConnection") as https:
        conn = https.return_value
        resp = conn.getresponse.return_value
        resp.status = 200

        def fake_request(method, path, body, headers):
            assert (method, path) == ("POST", "/chat/completions")
            assert headers["Authorization"] == "Bearer sk-dummy-deepseek-r1-test-0001"
            payload = json.loads(body)
            assert payload["model"] == "deepseek-chat"
            assert payload["temperature"] == 0
            assert payload["max_tokens"] == 256
            assert payload["response_format"] == {"type": "json_object"}
            prompts.append(json.loads(payload["messages"][1]["content"]))
            resp.read.return_value = json.dumps({
                "model": "deepseek-chat",
                "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125,
                          "prompt_cache_hit_tokens": 60, "prompt_cache_miss_tokens": 40},
                "choices": [{"message": {"content": json.dumps(next(trace))}, "finish_reason": "stop"}],
            }).encode()

        conn.request.side_effect = fake_request
        provider = DeepSeekR1Provider.from_settings(opt_in=True, public_data=True)
        out = s.run(provider=provider, goal="优先补齐步行服务盲区，少占新增建设用地",
                    limits=Limits(max_steps=20, max_requests=12))

    assert out["status"] == "ok" and out["mode"] == "configured_remote" and out["model"] == "deepseek-chat"
    assert out["request_count"] == len(prompts) == len(TRACE)
    assert out["usage_totals"] == {
        "input_tokens": 100 * len(TRACE),
        "output_tokens": 25 * len(TRACE),
        "cache_read_tokens": 60 * len(TRACE),
        "total_tokens": 125 * len(TRACE),
    }
    assert s.candidates == {"A": "x1", "B": "x4"}
    assert not any(x in json.dumps(prompts) for x in ("x1", "x4", "secret", "Main St", "private-scope", "sk-dummy"))

    # Unsafe goal containing file path / coordinates must be rejected before any network call
    with patch("http.client.HTTPSConnection") as https_blocked:
        p2 = DeepSeekR1Provider.from_settings(opt_in=True, public_data=True)
        bad_out = Session().run(provider=p2, goal="Check C:/secret/file.json at 104.087, 30.670")
        assert bad_out["status"] == "blocked" and bad_out["reason_code"] == "INVALID_GOAL"
        https_blocked.assert_not_called()

    # UrbanDraw deepseek-flash relay path works when logged in (with Idempotency-Key & X-UD-Charged-Yuan)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("LLM_API_URL", "https://draw.239020.xyz/v1/chat/completions")
    monkeypatch.setenv("UD_LLM_MODEL", "deepseek-flash")
    from desktop.backend.harness_r0.provider import RelayProvider
    with patch.object(RelayProvider, "_session", return_value=(7, "ud_dev_dummy_token")):
        r_ready = DeepSeekR1Provider.readiness()
        assert r_ready["ready"] is True and r_ready["provider"] == "relay" and r_ready["model"] == "deepseek-flash"
        s_relay = Session()
        relay_trace = iter(TRACE[:3] + [stage("A", "site_1"), evaluate("A"), stage("B", "site_3"),
                                        evaluate("B"), cmd("compare")])
        with patch("http.client.HTTPSConnection") as https_relay:
            conn = https_relay.return_value
            resp = conn.getresponse.return_value
            resp.status = 200
            resp.getheader.return_value = "0.0004"

            def fake_relay_req(method, path, body, headers):
                assert (method, path) == ("POST", "/v1/chat/completions")
                assert headers["Authorization"] == "Bearer ud_dev_dummy_token"
                assert headers["Idempotency-Key"].startswith("r1_")
                assert json.loads(body)["model"] == "deepseek-flash"
                resp.read.return_value = json.dumps({
                    "model": "deepseek-flash",
                    "usage": {"prompt_tokens": 90, "completion_tokens": 20, "total_tokens": 110},
                    "choices": [{"message": {"content": json.dumps(next(relay_trace))}, "finish_reason": "stop"}],
                }).encode()

            conn.request.side_effect = fake_relay_req
            out_relay = s_relay.run(
                provider=DeepSeekR1Provider.from_settings(opt_in=True, public_data=True),
                goal="优先提升步行可达覆盖",
                limits=Limits(max_steps=20, max_requests=12),
            )
        assert out_relay["status"] == "ok" and out_relay["model"] == "deepseek-flash"
        assert len(out_relay["charged_yuan_history"]) == len(TRACE)
