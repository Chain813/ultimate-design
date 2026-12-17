"""R0 kernel invariants. No project I/O, no UI and no model traffic."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import unittest

from desktop.backend.harness_r0.contracts import (
    ContractError, digest, list_skills, strict_json, validate_action, validate_proposal,
)
from desktop.backend.harness_r0.kernel import Run


def run_for(skill="renewal_variants", **kwargs):
    base = dict(project_id="test", scope_ref="scope_1", versions={"permission": 1, "boundary_revision": 4},
                feature_refs=["gate_1", "gate_2", "court_1", "building_1", "corridor_1"],
                evidence={"gate_1": {"gate_access": {"authorized": True, "evidence_refs": ["ev_1"],
                                                       "verified": True, "access": "open"}}}, can_save=True)
    return Run(skill, **{**base, **kwargs})


QUERY = {"schema_version": "planning.request.v1", "intent": "request_evidence",
         "scope_ref": "scope_1", "feature_refs": ["gate_1"], "evidence_kind": "gate_access", "purpose": "walk_variant"}
ACTIONS = [{"op": "repair", "feature_ref": "building_1"}]
CONNECTION = {"op": "connect", "start_ref": "gate_1", "end_ref": "gate_2",
              "corridor_ref": "corridor_1", "width_m": 2.5}


class ContractsTest(unittest.TestCase):
    def test_strict_json(self):
        self.assertEqual(strict_json(' {"a":1} '), {"a": 1})
        for raw in ('null', '[]', '{"a":1,"a":2}', '{"n":NaN}', '{"n":1e9999}', '{"s":"\ud800"}',
                    '### {}', 'a' * 65537, 'null{}', '{"id":'):
            with self.subTest(raw=ascii(raw[:16])), self.assertRaises(ContractError):
                strict_json(raw)

    def test_action_schema_rejects_unknown_ops_references_and_geometry(self):
        run = run_for()
        self.assertEqual(validate_action(CONNECTION, run.feature_refs, run.evidence_refs), CONNECTION)
        for bad in [{"width_m": 0}, {"width_m": True}, {"width_m": float("nan")}, {"width_m": "2"},
                    {"start_ref": "gate_2"}, {"end_ref": "gate_999"}, {"geometry": [120, 50]},
                    {"evidence_refs": ["ev_private"]}, {"op": "remove"}, {"origin": "human"},
                    {"rationale": "C:\\file.pdf"}, {"rationale": "https://untrusted.example"}]:
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                validate_action({**CONNECTION, **bad}, run.feature_refs, run.evidence_refs)

    def test_requires_two_distinct_variants_and_scope(self):
        run = run_for()
        item = {"label": "A", "actions": ACTIONS}
        proposal = {"scope_ref": run.scope_ref, "mode": "full_proposal",
                    "variants": [item, {"label": "B", "actions": [CONNECTION]}]}
        args = run.scope_ref, run.feature_refs, run.evidence_refs
        self.assertEqual(validate_proposal(proposal, *args), proposal)
        for bad in [{"scope_ref": "other"}, {"variants": [item]}, {"variants": [item, item]},
                    {"project": "other"}, {"intent": "save"}, {"receipt": {"status": "ok"}}]:
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                validate_proposal({**proposal, **bad}, *args)

    def test_registry_isolated(self):
        skills = list_skills()
        skills[0]["actions"].append("save")
        self.assertNotIn("save", list_skills()[0]["actions"])
        with self.assertRaises(ContractError):
            run_for("arbitrary_tool")


class KernelTest(unittest.TestCase):
    def test_snapshot_stable_and_bound(self):
        versions = {"layers": {"editor": "v1"}}
        run = run_for(versions=versions)
        snapshot = run.snapshot_ref
        self.assertEqual(snapshot, run_for(versions=deepcopy(versions)).snapshot_ref)
        self.assertNotEqual(run.run_ref, run_for().run_ref)
        self.assertNotEqual(snapshot, run_for(versions=versions, project_id="other").snapshot_ref)
        versions["layers"]["editor"] = "v2"
        self.assertNotEqual(snapshot, run_for(versions=versions).snapshot_ref)
        self.assertNotEqual(run.versions, versions)
        self.assertFalse(run.check("test", versions))
        self.assertFalse(run.check("test", run.versions))
        self.assertEqual(run.request_evidence(QUERY)["status"], "stale")

    def test_evidence_once_model_repeated_human(self):
        run = run_for()
        self.assertEqual(run.inspect_evidence(QUERY)["status"], "ok")
        result = run.request_evidence(QUERY)
        self.assertEqual(result["facts"][0]["access"], "open")
        result["facts"][0]["access"] = "closed"
        self.assertEqual(run.request_evidence(QUERY)["reason_code"], "EVIDENCE_LIMIT")
        self.assertEqual(run.inspect_evidence(QUERY)["facts"][0]["access"], "open")
        self.assertEqual(run.inspect_evidence({**QUERY, "feature_refs": ["gate_2"]})["status"], "insufficient_data")

    def test_evidence_bound_and_redacted(self):
        run = run_for(evidence={"gate_1": {"gate_access": {"authorized": False, "evidence_refs": ["ev_1"]}}},
                      evidence_refs=["ev_1"])
        self.assertNotIn("ev_1", run.evidence_refs)
        self.assertEqual(run.inspect_evidence(QUERY)["status"], "blocked")
        self.assertFalse(run.inspect_evidence(QUERY)["evidence_refs"])
        for bad in [{"feature_refs": []}, {"feature_refs": ["wrong"]}, {"purpose": "renewal_review"},
                    {"feature_refs": ["gate_1"] * 4}, {"feature_refs": ["gate_1"] * 2}, {"scope_ref": "wrong"},
                    {"path": "evidence.pdf"}, {"intent": "save"}, {"evidence_kind": "sql"}]:
            with self.subTest(bad=bad):
                self.assertEqual(run_for().request_evidence({**QUERY, **bad})["status"], "blocked")
        self.assertEqual(run_for("street_diagnosis").request_evidence(QUERY)["status"], "blocked")

    def test_closed_access_is_known_unknown_access_is_not(self):
        evidence = {"gate_1": {"gate_access": {"verified": True, "evidence_refs": ["ev_1"], "access": "closed"}}}
        self.assertEqual(run_for(evidence=evidence).inspect_evidence(QUERY)["facts"][0]["access"], "closed")
        evidence["gate_1"]["gate_access"]["access"] = "unknown"
        self.assertEqual(run_for(evidence=evidence).inspect_evidence(QUERY)["status"], "insufficient_data")

    def test_unverified_or_changed_composite_unusable(self):
        run = run_for()
        ok = run.issue_composite(ACTIONS)
        args = dict(project_id="test", versions=run.versions, human_confirmed=True)
        self.assertEqual(ok["action_set_sha256"], digest(ACTIONS))
        self.assertTrue(run.can_adopt(ok, ACTIONS, **args))
        self.assertFalse(run.can_adopt(ok, ACTIONS, **{**args, "human_confirmed": False}))
        self.assertFalse(run.can_adopt(ok, [CONNECTION], **args))
        self.assertFalse(run.can_adopt({**ok, "metrics_rev": "altered"}, ACTIONS, **args))
        refused = run.issue_composite(ACTIONS, status="blocked", reason_code="CONFLICT")
        self.assertFalse(run.can_adopt(refused, ACTIONS, **args))
        self.assertFalse(run.can_adopt({**refused, "status": "ok"}, ACTIONS, **args))
        self.assertFalse(run.can_adopt(ok, ACTIONS, **args))

    def test_first_edit_invalidates_previous_receipt_even_without_new_composite(self):
        run = run_for()
        receipt = run.issue_composite(ACTIONS)
        run.invalidate_composite()
        run.invalidate_composite()
        self.assertFalse(run.can_adopt(receipt, ACTIONS, project_id="test", versions=run.versions, human_confirmed=True))
        self.assertTrue(run.can_preview)
        self.assertEqual(run.audit[-1]["event"], "composite_invalidated")

    def test_guards_and_cross_project(self):
        for run in [run_for(can_save=False), run_for(brief_confirmed=False), run_for(can_preview=False),
                    run_for("street_diagnosis")]:
            receipt = run.issue_composite(ACTIONS)
            self.assertFalse(run.can_adopt(receipt, ACTIONS, project_id="test", versions=run.versions, human_confirmed=True))
        run = run_for()
        receipt = run.issue_composite(ACTIONS)
        self.assertFalse(run.can_adopt(receipt, ACTIONS, project_id="other", versions=run.versions, human_confirmed=True))
        self.assertFalse(run.can_preview)

    def test_failed_commit_retry_and_success_is_single_use(self):
        run = run_for()
        receipt = run.issue_composite(ACTIONS)
        args = dict(project_id="test", versions=run.versions, human_confirmed=True)
        with self.assertRaises(ZeroDivisionError):
            run.adopt_once(receipt, ACTIONS, commit=lambda: 1 / 0, **args)
        self.assertEqual(run.adopt_once(receipt, ACTIONS, commit=lambda: "saved", **args), "saved")
        with self.assertRaises(ContractError):
            run.adopt_once(receipt, ACTIONS, commit=lambda: "duplicate", **args)

    def test_cancel_stops_lookup_dispatch_and_adoption(self):
        run = run_for()
        receipt = run.issue_composite(ACTIONS)
        run.cancel()
        self.assertEqual(run.request_evidence(QUERY)["reason_code"], "CANCELLED")
        self.assertFalse(run.can_adopt(receipt, ACTIONS, project_id="test", versions=run.versions, human_confirmed=True))
        with self.assertRaises(ContractError):
            run.reserve_request()

    def test_one_task_budget_concurrent(self):
        run = run_for()

        def attempt(_):
            try:
                return run.reserve_request()
            except ContractError as exc:
                self.assertEqual(exc.code, "REQUEST_LIMIT")
                return 0

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(12))), [0] * 7 + list(range(1, 6)))
        self.assertEqual(run.request_count, 5)
