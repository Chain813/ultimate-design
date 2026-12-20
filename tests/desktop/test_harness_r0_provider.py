"""Offline protocol and transport tests. No real configuration, network or credentials."""
import json
import os
import unittest
from unittest.mock import patch

from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.kernel import Run
from desktop.backend.harness_r0.provider import (
    ConfiguredProvider, DeepSeekProvider, OfflineProvider, RelayProvider, build_context, run_assistant,
)


QUERY = {"schema_version": "planning.request.v1", "intent": "request_evidence",
         "scope_ref": "scope_1", "feature_refs": ["gate_1"], "evidence_kind": "gate_access", "purpose": "walk_variant"}
REPAIR = {"op": "repair", "feature_ref": "bldg_1", "evidence_refs": ["ev_1"]}
OPEN = {"op": "open_existing_gate", "feature_ref": "gate_1"}
NEEDS = {"op": "needs_verification", "feature_ref": "gate_1"}
AB = {"scope_ref": "scope_1", "mode": "full_proposal",
      "variants": [{"label": "A", "actions": [REPAIR]}, {"label": "B", "actions": [OPEN]}]}
PATCH = {"scope_ref": "scope_1", "mode": "patch_actions", "replacements": [{"id": "B1", "action": NEEDS}]}
OK = {"status": "ok", "reason_code": "OK", "action_receipts": []}
BLOCKED = {"status": "blocked", "reason_code": "POLICY",
           "action_receipts": [{"id": "A1", "status": "ok"},
                               {"id": "B1", "status": "blocked", "feature_ref": "gate_1", "reason_code": "LOCKED"}]}
FEATURES = [
    {"properties": {"kind": "gate", "feature_ref": "gate_1", "selected": True, "address": "private-address",
                    "source": "C:/private-file.pdf"}, "geometry": {"type": "Point", "coordinates": [11, 22]}},
    {"properties": {"kind": "building", "feature_ref": "bldg_1", "evidence_refs": ["ev_1"]}},
]


def local_run():
    run = Run("renewal_variants", project_id="demo", versions={"boundary_revision": 1},
              scope_ref="scope_1", feature_refs=["gate_1", "bldg_1"],
              evidence_refs=["ev_1"], evidence={"gate_1": {"gate_access": {
                  "verified": True, "evidence_refs": ["ev_2"], "access": "open", "filename": "private.jpg"}}})
    return run, build_context(run, FEATURES)


class ProtocolTests(unittest.TestCase):
    def test_local_context_filters_geometry_and_text(self):
        run, context = local_run()
        self.assertEqual(context, build_context(run, FEATURES[::-1]))
        self.assertNotIn("private", json.dumps(context))
        self.assertNotIn("coordinates", json.dumps(context))
        tiny = build_context(run, FEATURES, max_bytes=1)
        self.assertEqual(tiny["global"]["counts"], context["global"]["counts"])
        self.assertEqual(tiny["global"]["omitted_counts"], {"gate": 1, "building": 1})
        with self.assertRaises(ContractError):
            run_assistant(run, {**context, "file": "private.pdf"}, OfflineProvider([AB]))
        self.assertEqual(run.request_count, 0)

    def test_evidence_then_preview_and_replay(self):
        calls = []
        run, context = local_run()
        provider = OfflineProvider([QUERY, AB])

        def preview(data):
            calls.append(data)
            return OK

        result = run_assistant(run, context, provider, preview=preview)
        self.assertEqual(result["mode"], "offline_fixture")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["proposal"], AB)
        self.assertEqual(result["receipt"]["facts"][0]["access"], "open")
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["request_count"], 2)
        self.assertTrue(all(record["usage"] is None for record in result["history"]))
        result["proposal"]["scope_ref"] = "altered"
        replay = run_assistant(run, context, provider, preview=preview)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["proposal"], AB)
        self.assertEqual(len(calls), 1)
        self.assertEqual(run.request_count, 2)

    def test_bad_json_gets_one_retry_including_budget(self):
        result = run_assistant(*local_run(), OfflineProvider(["{", "{", AB]), preview=lambda _: OK)
        self.assertEqual(result["reason_code"], "INVALID_JSON")
        self.assertEqual(result["request_count"], 2)
        self.assertIsNone(result["preview"])

    def test_max_five_includes_format_query_and_patch(self):
        invocations = []
        run, context = local_run()
        run.reserve_request()  # One brief request already consumed by the job host.

        def preview(proposal):
            invocations.append(proposal)
            return {**BLOCKED, "action_receipts": [dict(BLOCKED["action_receipts"][1],
                                                         reason_code="RULE_" + str(len(invocations)))]}

        result = run_assistant(run, context, OfflineProvider(["{", QUERY, AB, PATCH, PATCH]), preview=preview)
        self.assertEqual(result["request_count"], 5)
        self.assertEqual(result["reason_code"], "REQUEST_LIMIT")
        self.assertEqual(len(invocations), 2)
        self.assertEqual(result["proposal"]["variants"][0], AB["variants"][0])

    def test_only_blocked_action_is_repaired(self):
        replies = iter([BLOCKED, OK])
        result = run_assistant(*local_run(), OfflineProvider([AB, PATCH]), preview=lambda _: next(replies))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["proposal"]["variants"][0], AB["variants"][0])
        self.assertEqual(result["proposal"]["variants"][1]["actions"], [NEEDS])
        bad = {**PATCH, "replacements": [{"id": "A1", "action": NEEDS}]}
        denied = run_assistant(*local_run(), OfflineProvider([AB, bad]), preview=lambda _: BLOCKED)
        self.assertEqual(denied["reason_code"], "PATCH_NOT_BLOCKED")
        self.assertEqual(denied["proposal"], AB)

    def test_stop_repeating_failure(self):
        result = run_assistant(*local_run(), OfflineProvider([AB, PATCH, PATCH]), preview=lambda _: BLOCKED)
        self.assertEqual(result["request_count"], 2)
        self.assertEqual(result["reason_code"], "REPEATED_BLOCK")

    def test_stop_when_one_failure_persists_even_if_another_is_added(self):
        extra = {"id": "A1", "status": "blocked", "reason_code": "FLOOR", "feature_ref": "bldg_1"}
        replies = iter([BLOCKED, {**BLOCKED, "action_receipts": [extra, BLOCKED["action_receipts"][1]]}])
        result = run_assistant(*local_run(), OfflineProvider([AB, PATCH]), preview=lambda _: next(replies))
        self.assertEqual(result["request_count"], 2)
        self.assertEqual(result["reason_code"], "REPEATED_BLOCK")

    def test_non_numeric_rationales_only(self):
        bad = {**AB, "variants": [{"label": "A", "actions": [{**REPAIR, "rationale": "改善通行率90%"}]},
                                AB["variants"][1]]}
        result = run_assistant(*local_run(), OfflineProvider([bad]), preview=lambda _: self.fail())
        self.assertEqual(result["reason_code"], "UNVERIFIED_EXPLANATION")
        self.assertIsNone(result["proposal"])

    def test_missing_data_not_repaired(self):
        result = run_assistant(*local_run(), OfflineProvider([AB, PATCH]), preview=lambda _: {
            "status": "insufficient_data", "reason_code": "OPENING_HOURS_UNKNOWN"})
        self.assertEqual(result["request_count"], 1)
        self.assertEqual(result["status"], "insufficient_data")

    def test_no_saving_or_forged_actions(self):
        for payload in [{**AB, "status": "ok"}, {**AB, "mode": "adopt"}, {**AB, "write": True},
                        {**QUERY, "feature_refs": ["private"]}, {**QUERY, "file": "test.pdf"}]:
            result = run_assistant(*local_run(), OfflineProvider([payload]), preview=lambda _: self.fail())
            self.assertEqual(result["status"], "blocked")
            self.assertIsNone(result["proposal"])

    def test_diagnostic_refuses_proposal_and_numbers(self):
        def diagnose(answer):
            run = Run("street_diagnosis", project_id="demo", versions={"workspace": "r1"},
                      feature_refs=["road_1"], scope_ref="scope_1")
            return run_assistant(run, build_context(run, [{"feature_ref": "road_1", "kind": "road"}]),
                                 OfflineProvider([answer]))

        text = {"intent": "explain", "scope_ref": "scope_1", "text": "建议现场踏勘，核实覆盖率。"}
        self.assertEqual(diagnose(text)["reason_code"], "QUALITATIVE_ONLY")
        self.assertEqual(diagnose({**text, "text": "提升99%"})["reason_code"], "UNVERIFIED_EXPLANATION")
        self.assertEqual(diagnose(AB)["status"], "blocked")

    def test_late_results_cannot_be_adopted(self):
        run, ctx = local_run()

        def cancel_and_return(_):
            run.cancel()
            return OK

        result = run_assistant(run, ctx, OfflineProvider([AB]), preview=cancel_and_return)
        self.assertEqual(result["reason_code"], "CANCELLED")
        self.assertIsNone(result["proposal"])
        self.assertIsNone(result["preview"])


class LocalAdapterTests(unittest.TestCase):
    @patch.dict(os.environ, {"LLM_API_URL": "http://localhost:11434", "LLM_MODEL": "test:1b",
                             "UD_LLM_MODEL": ""})
    @patch("src.config.user_settings._load_raw_user_settings", return_value={})
    def test_explicit_opt_in_and_loopback_only(self, _):
        self.assertTrue(ConfiguredProvider.is_configured())
        with self.assertRaises(ContractError):
            ConfiguredProvider.from_settings()
        self.assertEqual(ConfiguredProvider.from_settings(local_opt_in=True).host, "127.0.0.1")
        for url in ("https://remote.example", "http://127.0.0.1:11434/api/unrelated",
                    "http://u:p@localhost:11434", "http://localhost:11434?foo=bar", "http://localhost:8080"):
            with self.subTest(url=url), patch.dict(os.environ, {"LLM_API_URL": url}):
                self.assertFalse(ConfiguredProvider.is_configured())
        self.assertRaises(ContractError, ConfiguredProvider, "127.0.0.1", "large:cloud")

    @patch.object(ConfiguredProvider, "_post")
    def test_no_cloud_handoff_on_loopback(self, post):
        post.return_value = {"details": {"family": "test"}, "remote_host": "remote.example"}
        result = run_assistant(*local_run(), ConfiguredProvider("127.0.0.1", "test"))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args.args, ("/api/show", {"model": "test"}))

    @patch.object(ConfiguredProvider, "_post")
    def test_stubbed_local_transport_no_private_data(self, post):
        post.side_effect = [{"details": {"family": "local"}}, {"done": True, "prompt_eval_count": 19, "eval_count": 8,
                            "message": {"content": json.dumps(AB)}}]
        result = run_assistant(*local_run(), ConfiguredProvider("127.0.0.1", "test"), preview=lambda _: OK)
        self.assertEqual(result["mode"], "configured_local")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["history"][0]["usage"]["input_tokens"], 19)
        self.assertEqual(post.call_args.args[0], "/api/chat")
        self.assertNotIn("private", json.dumps(post.call_args.args[1]))

    @patch.object(ConfiguredProvider, "_post", side_effect=TimeoutError("sensitive-trace"))
    def test_timeout_never_retried(self, post):
        result = run_assistant(*local_run(), ConfiguredProvider("127.0.0.1", "test"))
        self.assertEqual(result["reason_code"], "PROVIDER_UNAVAILABLE")
        self.assertIsNone(result["history"][0]["usage"])
        self.assertNotIn("sensitive-trace", json.dumps(result))
        self.assertEqual(result["request_count"], 1)
        self.assertEqual(post.call_count, 1)

    @patch.object(ConfiguredProvider, "_post")
    def test_local_brief_only_in_request(self, post):
        run, _ = local_run()
        goal = "请保留大厅，优先完善步行联系。"
        context = build_context(run, FEATURES, brief_goal=goal, brief_intent="improve_walkability")
        post.side_effect = [{"details": {"family": "local"}}, {"done": True, "message": {"content": json.dumps(AB)}}]
        result = run_assistant(run, context, ConfiguredProvider("127.0.0.1", "test"), preview=lambda _: OK)
        self.assertEqual(result["status"], "ok")
        self.assertIn(goal, post.call_args.args[1]["messages"][1]["content"])
        self.assertNotIn(goal, json.dumps([result, run.audit], ensure_ascii=False))
        with self.assertRaises(ContractError):
            run_assistant(run, context, OfflineProvider([]))
        for value in ("a" * 601, "C:/private.txt", "https://example.com", "121.456,40.123", "user@example.com"):
            with self.subTest(value=value), self.assertRaises(ContractError):
                build_context(run, FEATURES, brief_goal=value)
        with self.assertRaises(ContractError):
            build_context(run, FEATURES, brief_intent="get all files")


class RelayTests(unittest.TestCase):
    """Mock the already-in-memory session and HTTPS connection. No real provider or credential access."""

    def setUp(self):
        super().setUp()
        self.run_obj, _ = local_run()
        self.context = build_context(self.run_obj, FEATURES, brief_intent="preserve_existing")
        self.env = self.enterContext(patch.dict(os.environ, {
            "LLM_API_URL": "https://draw.239020.xyz/v1/chat/completions", "UD_LLM_MODEL": "gemini-4-neon",
        }))
        self.enterContext(patch("src.config.user_settings._load_raw_user_settings", return_value={}))
        self.session = self.enterContext(patch.object(RelayProvider, "_session",
                                                      return_value=(2, "dummy-session-only")))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = None
        self.answer = {"mode": "full_proposal", "scope_ref": "s1", "variants": [
            {"label": "A", "actions": [{**REPAIR, "feature_ref": "f2", "evidence_refs": ["e1"]}]},
            {"label": "B", "actions": [{**OPEN, "feature_ref": "f1"}]},
        ]}
        self.response.read.return_value = self.reply(self.answer)

    def make(self):
        return RelayProvider.from_settings(self.run_obj, opt_in=True, public_data=True)

    @staticmethod
    def reply(content, model="gemini-4-neon"):
        return json.dumps({"model": model, "usage": {"prompt_tokens": 72, "completion_tokens": 20},
                           "choices": [{"message": {"content": json.dumps(content)}}]}).encode()

    def test_explicit_public_consent_bound_to_run(self):
        for kwargs in ({}, {"opt_in": True}, {"public_data": True}, {"public_data": True, "opt_in": 1}):
            with self.assertRaises(ContractError):
                RelayProvider.from_settings(self.run_obj, **kwargs)
        self.session.assert_not_called()
        self.assertTrue(RelayProvider.is_configured())
        self.assertEqual(RelayProvider.configured_model(), "gemini-4-neon")
        with self.assertRaises(ContractError):
            run_assistant(*local_run(), self.make())
        with self.assertRaises(ContractError):
            run_assistant(self.run_obj, {**self.context, "brief_goal": "private"}, self.make())
        self.https.assert_not_called()

    def test_disallows_untrusted_origins_unconfigured_and_wrong_model(self):
        for endpoint in ("https://draw.239020.xyz.evil/v1", "https://u@draw.239020.xyz",
                         "http://draw.239020.xyz", "https://draw.239020.xyz:444",
                         "https://draw.239020.xyz/api", "https://draw.239020.xyz?text=test"):
            with self.subTest(endpoint=endpoint), patch.dict(os.environ, {"LLM_API_URL": endpoint}):
                self.assertFalse(RelayProvider.is_configured())
        with patch.dict(os.environ, {"UD_LLM_MODEL": "unlisted-model-x"}):
            self.assertFalse(RelayProvider.is_configured())
        with patch.dict(os.environ, {"UD_LLM_MODEL": "deepseek-flash"}):
            self.assertTrue(RelayProvider.is_configured())
            self.assertEqual(RelayProvider.configured_model(), "deepseek-flash")
        self.session.return_value = (2, "")
        self.assertFalse(RelayProvider.is_configured())
        self.https.assert_not_called()

    def test_single_mocked_request_no_raw_handles_redacted_ledger(self):
        relay = self.make()
        result = run_assistant(self.run_obj, self.context, relay, preview=lambda _: OK)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["mode"], "configured_remote")
        self.assertEqual(result["proposal"], AB)
        self.assertEqual(result["history"][0]["usage"]["input_tokens"], 72)
        self.https.assert_called_once()
        self.assertEqual(self.https.call_args.args[0], "draw.239020.xyz")
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer dummy-session-only")
        self.assertTrue(headers["Idempotency-Key"].startswith("llm_"))
        payload = json.loads(body)
        self.assertEqual(set(payload), {"model", "stream", "messages"})
        self.assertFalse(payload["stream"])
        self.assertIn("preserve_existing", payload["messages"][1]["content"])
        for raw in ("gate_1", "scope_1", "ev_1", "bldg_1", "private", "dummy-session-only", "coordinates"):
            self.assertNotIn(raw, body.decode())
        self.assertNotIn("dummy-session-only", json.dumps([result, self.run_obj.audit]))
        self.assertTrue(run_assistant(self.run_obj, self.context, relay)["replayed"])
        self.conn.request.assert_called_once()

    def test_unknown_alias_and_changed_model_response_rejected(self):
        self.response.read.return_value = self.reply(AB)
        denied = run_assistant(self.run_obj, self.context, self.make(), preview=lambda _: self.fail())
        self.assertEqual(denied["status"], "blocked")
        self.run_obj, self.context = local_run()
        self.response.read.return_value = self.reply(self.answer, model="other")
        denied = run_assistant(self.run_obj, self.context, self.make(), preview=lambda _: self.fail())
        self.assertEqual(denied["reason_code"], "RELAY_MODEL_MISMATCH")

    def test_no_follow_no_retry_and_no_credential_in_errors(self):
        for status in (302, 401, 402, 500):
            self.run_obj, self.context = local_run()
            self.response.status = status
            result = run_assistant(self.run_obj, self.context, self.make())
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["request_count"], 1)
            self.assertIsNone(result["history"][0]["usage"])
        self.assertEqual(self.conn.request.call_count, 4)
        self.response.read.assert_not_called()

    def test_chat_chain_aliases_facts_and_only_discloses_the_rejected_op(self):
        query = {**QUERY, "scope_ref": "s1", "feature_refs": ["f1"]}
        self.answer["variants"][1]["actions"][0].update(rationale="not-in-patch", evidence_refs=["e2"])
        edit = {"mode": "patch_actions", "scope_ref": "s1",
                "replacements": [{"id": "B1", "action": {**NEEDS, "feature_ref": "f1"}}]}
        self.response.getheader.side_effect = ["0.0035", None, "not-money"]
        self.response.read.side_effect = [self.reply(value) for value in (query, self.answer, edit)]
        previews = iter([BLOCKED, OK])
        result = run_assistant(self.run_obj, self.context, self.make(), preview=lambda _: next(previews))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["proposal"]["variants"][1]["actions"], [NEEDS])
        self.assertEqual([r["charged_yuan"] for r in result["history"]], ["0.0035", None, None])
        self.assertTrue(all(r["elapsed_ms"] >= 0 for r in result["history"]))
        calls = self.conn.request.call_args_list
        self.assertEqual(len({c.args[3]["Idempotency-Key"] for c in calls}), 3)
        prompt = json.loads(json.loads(calls[-1].args[2])["messages"][1]["content"])
        self.assertEqual(prompt["evidence"]["facts"][0]["evidence_refs"], ["e2"])
        self.assertEqual(prompt["blocked_actions"], [{"id": "B1", "feature_ref": "f1", "reason_code": "LOCKED",
                                                      "action": {"op": "open_existing_gate", "feature_ref": "f1",
                                                                 "evidence_refs": ["e2"]}}])
        self.assertNotIn("not-in-patch", json.dumps(prompt))

    def test_late_failure_after_cancellation_hides_last_preview(self):
        def request(*_):
            if self.conn.request.call_count == 2:
                self.run_obj.cancel()
                raise TimeoutError("network error")

        self.conn.request.side_effect = request
        result = run_assistant(self.run_obj, self.context, self.make(), preview=lambda _: BLOCKED)
        self.assertEqual(result["reason_code"], "CANCELLED")
        self.assertEqual(result["request_count"], 2)
        self.assertIsNone(result["proposal"])
        self.assertIsNone(result["preview"])

    def test_bound_session_cannot_move_to_another_account(self):
        relay = self.make()
        self.session.return_value = (3, "another-session-only")
        with self.assertRaisesRegex(ContractError, "STALE_SNAPSHOT"):
            run_assistant(self.run_obj, self.context, relay)
        self.assertTrue(self.run_obj.stale)
        self.https.assert_not_called()

    def test_bound_model_cannot_change_after_confirmation(self):
        relay = self.make()
        with patch.dict(os.environ, {"UD_LLM_MODEL": "gemini-4-carbon"}):
            with self.assertRaisesRegex(ContractError, "STALE_SNAPSHOT"):
                run_assistant(self.run_obj, self.context, relay)
        self.assertTrue(self.run_obj.stale)
        self.https.assert_not_called()


class DeepSeekTests(unittest.TestCase):
    """Offline mocked tests for cost-capped direct DeepSeek R0 adapter."""

    def setUp(self):
        super().setUp()
        self.run_obj, _ = local_run()
        self.context = build_context(self.run_obj, FEATURES, brief_intent="improve_walkability")
        self.env = self.enterContext(patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "sk-dummy-deepseek-test-key-0001",
        }))
        self.enterContext(patch("src.config.user_settings._load_raw_user_settings", return_value={}))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.answer = {"mode": "full_proposal", "scope_ref": "s1", "variants": [
            {"label": "A", "actions": [{**REPAIR, "feature_ref": "f2", "evidence_refs": ["e1"]}]},
            {"label": "B", "actions": [{**OPEN, "feature_ref": "f1"}]},
        ]}
        self.response.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 180, "completion_tokens": 42, "total_tokens": 222,
                      "prompt_cache_hit_tokens": 64, "prompt_cache_miss_tokens": 116},
            "choices": [{"message": {"content": json.dumps(self.answer)}, "finish_reason": "stop"}],
        }).encode()

    def make(self):
        return DeepSeekProvider.from_settings(self.run_obj, opt_in=True, public_data=True)

    def test_requires_explicit_consent_and_rejects_placeholders(self):
        for kwargs in ({}, {"opt_in": True}, {"public_data": True}):
            with self.assertRaises(ContractError):
                DeepSeekProvider.from_settings(self.run_obj, **kwargs)
        for bad_key in ("", "YOUR_DEEPSEEK_API_KEY", "PLACEHOLDER", "short", "sk-bad key with space"):
            with self.subTest(bad_key=bad_key), patch.dict(os.environ, {"DEEPSEEK_API_KEY": bad_key}):
                self.assertFalse(DeepSeekProvider.is_configured())
                self.assertIsNone(DeepSeekProvider.configured_model())
        self.https.assert_not_called()

    def test_aliased_json_request_cost_caps_and_usage_capture(self):
        provider = self.make()
        result = run_assistant(self.run_obj, self.context, provider, preview=lambda _: OK)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["mode"], "configured_remote")
        self.assertEqual(result["model"], "deepseek-chat")
        self.assertEqual(result["proposal"], AB)
        self.assertEqual(result["history"][0]["usage"]["input_tokens"], 180)
        self.assertEqual(result["history"][0]["usage"]["cache_read_tokens"], 64)
        self.assertIsNone(result["history"][0]["charged_yuan"])
        self.https.assert_called_once_with("api.deepseek.com", 443, timeout=60)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer sk-dummy-deepseek-test-key-0001")
        payload = json.loads(body)
        self.assertEqual(payload["model"], "deepseek-chat")
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["max_tokens"], 1024)
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        for secret in ("gate_1", "scope_1", "ev_1", "bldg_1", "private", "sk-dummy-deepseek"):
            self.assertNotIn(secret, body.decode())
        self.assertNotIn("sk-dummy-deepseek", json.dumps([result, self.run_obj.audit]))

    def test_error_mapping_no_retry_and_key_rotation_invalidation(self):
        for status, expected in ((401, "DEEPSEEK_AUTH_ERROR"), (402, "DEEPSEEK_BALANCE_LOW"),
                                 (429, "DEEPSEEK_RATE_LIMITED"), (500, "DEEPSEEK_UNAVAILABLE")):
            self.run_obj, self.context = local_run()
            self.response.status = status
            out = run_assistant(self.run_obj, self.context, self.make())
            self.assertEqual(out["status"], "blocked")
            self.assertEqual(out["reason_code"], expected)
            self.assertEqual(out["request_count"], 1)
        self.run_obj, self.context = local_run()
        provider = self.make()
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-rotated-different-key-9999"}):
            with self.assertRaisesRegex(ContractError, "STALE_SNAPSHOT"):
                run_assistant(self.run_obj, self.context, provider)
        self.assertTrue(self.run_obj.stale)
