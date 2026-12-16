"""One local, server-owned planning run. No UI, database, network or provider imports."""
from __future__ import annotations

from copy import deepcopy
from threading import RLock
from uuid import uuid4

from .contracts import (ContractError, MAX_REQUESTS, PURPOSES, SKILLS, STATUSES,
                        digest, fields, list_skills, refs, require_ref)


class Run:
    """Bind capabilities to a frozen scope. Construct from trusted local state only.

    The host confirms the brief before creating a run. It supplies workspace,
    boundary, permission, layer and evidence revisions in versions and checks
    them again before serving/committing an artifact. No browser or model may
    submit capabilities, project versions, rule results or a computed receipt.
    """

    def __init__(self, skill_id, *, project_id, versions, scope_ref, feature_refs, evidence=None,
                 evidence_refs=(), run_ref=None, can_preview=True, can_save=False, brief_confirmed=True):
        if not isinstance(skill_id, str) or skill_id not in SKILLS:
            raise ContractError("UNKNOWN_SKILL")
        if (not project_id or type(versions) is not dict or not versions
                or isinstance(feature_refs, str) or isinstance(evidence_refs, str)):
            raise ContractError("INVALID_SNAPSHOT")
        self._lock = RLock()
        self._skill = skill_id
        self._project = project_id
        self._scope = require_ref(scope_ref)
        self._run = require_ref(run_ref) if run_ref is not None else "run_" + uuid4().hex
        self._versions = deepcopy(versions)
        self._version_hash = digest(versions)
        self._features = frozenset(require_ref(ref) for ref in feature_refs)
        self._evidence = deepcopy(evidence or {})
        allowed = {require_ref(ref) for ref in evidence_refs}
        denied = set()
        for feature, kinds in self._evidence.items():
            if feature not in self._features or type(kinds) is not dict:
                raise ContractError("EVIDENCE_OUT_OF_SCOPE")
            for kind, entry in kinds.items():
                if kind not in PURPOSES or type(entry) is not dict or type(entry.get("evidence_refs")) is not list:
                    raise ContractError("INVALID_EVIDENCE")
                target = allowed if entry.get("authorized", True) is True else denied
                target.update(require_ref(e) for e in entry["evidence_refs"])
        self._evidence_refs = frozenset(allowed - denied)
        self._preview = can_preview is True and brief_confirmed is True
        self._save = self._preview and can_save is True
        self._snapshot = "ss_" + digest({
            "project": self._project, "versions": self._versions, "scope": self._scope,
            "features": sorted(self._features), "evidence": self._evidence,
            "evidence_refs": sorted(self._evidence_refs), "preview": self._preview, "save": self._save,
        })
        self._cancelled = self._stale = self._evidence_used = self._adopted = False
        self._attempts = 0
        self._last_receipt = None
        self._events = []
        self._replies = {}
        self._inflight = set()
        self._log("created", skill_id=skill_id, snapshot_ref=self.snapshot_ref)

    @property
    def run_ref(self):
        return self._run

    @property
    def snapshot_ref(self):
        return self._snapshot

    @property
    def scope_ref(self):
        return self._scope

    @property
    def skill_id(self):
        return self._skill

    @property
    def feature_refs(self):
        return self._features

    @property
    def evidence_refs(self):
        return self._evidence_refs

    @property
    def versions(self):
        return deepcopy(self._versions)

    @property
    def audit(self):
        with self._lock:
            return deepcopy(self._events)

    @property
    def request_count(self):
        return self._attempts

    @property
    def can_preview(self):
        return self._preview and not (self._cancelled or self._stale or self._adopted)

    @property
    def cancelled(self):
        return self._cancelled

    @property
    def stale(self):
        return self._stale

    def _log(self, event, **details):
        self._events.append({"event": event, "seq": len(self._events) + 1, **details})

    def check(self, project_id, versions):
        """A stale run is terminal, even if the UI later switches back."""
        with self._lock:
            if project_id != self._project or digest(versions) != self._version_hash:
                self.invalidate()
            return not (self._cancelled or self._stale)

    def invalidate(self):
        """Invalidate a frozen task on any session, source or permission change."""
        with self._lock:
            if not self._stale:
                self._log("stale")
            self._stale = True
            self._replies.clear()

    def cancel(self):
        with self._lock:
            if not self._cancelled:
                self._log("cancelled")
            self._cancelled = True
            self._replies.clear()

    def _require_active(self):
        if self._stale:
            raise ContractError("STALE_SNAPSHOT")
        if self._cancelled:
            raise ContractError("CANCELLED")
        if not self.can_preview:
            raise ContractError("PREVIEW_DENIED")

    def receipt(self, status="ok", reason_code="OK", *, evidence_refs=(), artifact_ref=None, **extra):
        if status not in STATUSES:
            raise ContractError("INVALID_STATUS")
        with self._lock:
            if self._stale or self._cancelled:
                status, reason_code = ("stale", "STALE_SNAPSHOT") if self._stale else ("blocked", "CANCELLED")
                extra, evidence_refs, artifact_ref = {}, (), None
            evidence_refs = refs(list(evidence_refs), self._evidence_refs, "UNKNOWN_EVIDENCE", upper=4096)
            return {
                **deepcopy(extra), "schema_version": "planning.receipt.v1",
                "run_ref": self.run_ref, "snapshot_ref": self.snapshot_ref, "scope_ref": self.scope_ref,
                "status": status, "reason_code": reason_code, "evidence_refs": evidence_refs,
                "artifact_ref": require_ref(artifact_ref) if artifact_ref is not None else None,
            }

    def inspect_evidence(self, payload):
        """Local evidence cards can be revisited. They never grant model access."""
        return self._lookup(payload, model=False)

    def request_evidence(self, payload):
        return self._lookup(payload, model=True)

    def _lookup(self, payload, *, model):
        with self._lock:
            try:
                if self._stale or self._cancelled:
                    return self.receipt()
                if model:
                    self._require_active()
                    if self._evidence_used:
                        raise ContractError("EVIDENCE_LIMIT")
                    self._evidence_used = True
                fields(payload, ("schema_version", "intent", "scope_ref", "feature_refs", "evidence_kind", "purpose"))
                if payload["schema_version"] != "planning.request.v1" or payload["intent"] != "request_evidence":
                    raise ContractError("INVALID_SCHEMA")
                if payload["scope_ref"] != self.scope_ref:
                    raise ContractError("SCOPE_MISMATCH")
                kind = payload["evidence_kind"]
                if kind not in SKILLS[self._skill]["evidence_catalog"] or PURPOSES[kind] != payload["purpose"]:
                    raise ContractError("EVIDENCE_DENIED")
                targets = refs(payload["feature_refs"], self._features, "UNKNOWN_FEATURE", lower=1, upper=3)
                facts, ids = [], set()
                for ref in targets:
                    record = self._evidence.get(ref, {}).get(kind, {})
                    if record.get("authorized", True) is not True:
                        raise ContractError("EVIDENCE_DENIED")
                    cited = refs(record.get("evidence_refs", []), self._evidence_refs, "EVIDENCE_DENIED")
                    access = record.get("access", "unknown")
                    if access not in ("open", "closed", "unknown"):
                        access = "unknown"
                    verified = bool(cited) and record.get("verified") is True
                    if kind in ("gate_access", "walk_access", "corridor_permission", "courtyard_access"):
                        verified = verified and access != "unknown"
                    facts.append({"feature_ref": ref, "evidence_kind": kind, "evidence_refs": list(cited),
                                  "verified": verified, "access": access if verified else "unknown"})
                    ids.update(cited)
                known = all(row["verified"] for row in facts)
                code = "OK" if known else ("ACCESS_TIME_UNVERIFIED" if kind == "gate_access" else "EVIDENCE_MISSING")
                result = self.receipt("ok" if known else "insufficient_data", code, evidence_refs=sorted(ids),
                                      artifact_ref="ev_" + digest([self._snapshot, payload])[:24], facts=facts)
            except ContractError as exc:
                result = self.receipt("blocked", exc.code)
            self._log("evidence", model=model, status=result["status"], reason_code=result["reason_code"],
                      evidence_refs=list(result["evidence_refs"]))
            return result

    def invalidate_composite(self):
        """Reject previous C even if the following redesign is itself invalid."""
        with self._lock:
            if self._last_receipt is not None:
                self._log("composite_invalidated", receipt_sha256=self._last_receipt)
                self._last_receipt = None

    def issue_composite(self, actions, *, status="ok", reason_code="OK", evidence_refs=(), artifact_ref=None):
        """Only call on a full, locally re-evaluated action set, never a model status."""
        with self._lock:
            self._last_receipt = None
            if self._skill != "renewal_variants" or not self.can_preview or not actions:
                return self.receipt("blocked", "COMPOSITE_DENIED")
            result = self.receipt(
                status, reason_code, evidence_refs=evidence_refs, artifact_ref=artifact_ref or "combo_" + uuid4().hex,
                action_set_sha256=digest(actions), ruleset_rev=self._versions.get("ruleset_rev", "r0"),
                metrics_rev=self._versions.get("metrics_rev", "r0"), receipt_ref="receipt_" + uuid4().hex,
            )
            self._last_receipt = digest(result)
            self._log("composite", receipt_sha256=self._last_receipt, status=status)
            return result

    def can_adopt(self, receipt, actions, *, project_id, versions, human_confirmed=False):
        with self._lock:
            return (self.check(project_id, versions) and self.can_preview and self._save
                    and human_confirmed is True and type(receipt) is dict and receipt.get("status") == "ok"
                    and digest(receipt) == self._last_receipt and receipt.get("action_set_sha256") == digest(actions))

    def adopt_once(self, receipt, actions, *, project_id, versions, human_confirmed=False, commit):
        """Host callback must recheck the project revision inside its DB transaction."""
        with self._lock:
            if not self.can_adopt(receipt, actions, project_id=project_id, versions=versions,
                                  human_confirmed=human_confirmed):
                raise ContractError("ADOPTION_DENIED")
            self._adopted = True
            try:
                result = commit()
            except Exception:
                self._adopted = False
                raise
            self._log("adopted", receipt_sha256=self._last_receipt)
            return result

    def reserve_request(self):
        """Charge the schedule before transport, including failures and retries."""
        with self._lock:
            self._require_active()
            if self._attempts >= MAX_REQUESTS:
                raise ContractError("REQUEST_LIMIT")
            self._attempts += 1
            self._log("request", attempt=self._attempts)
            return self._attempts

    def start_assistant(self, key):
        """Return an existing local result, reject racing duplicate dispatches."""
        with self._lock:
            self._require_active()
            if key in self._replies:
                self._log("replay", key=key)
                return deepcopy(self._replies[key])
            if self._inflight:
                raise ContractError("BUSY")
            self._inflight.add(key)
            self._log("assistant_started", key=key)
            return None

    def finish_assistant(self, key, reply):
        with self._lock:
            self._inflight.discard(key)
            if not self.can_preview:
                return
            if reply is not None:
                self._replies[key] = deepcopy(reply)
                self._log("assistant_finished", key=key, reason_code=reply["reason_code"])
