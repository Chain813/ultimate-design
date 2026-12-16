"""Closed R0 planning contracts shared by manual and model-driven previews.

All IDs passed to a model are local opaque handles, never paths or query strings.
No geometry, result status, scores, origin or write operation is accepted here.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import math
import re


class ContractError(ValueError):
    """Safe, non-data-bearing return code for the UI and audit log."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


MAX_REQUESTS = 5
MAX_ACTIONS = 32
MAX_REPLY_BYTES = 65536
ACTIONS = ("repair", "reuse", "open_existing_gate", "connect", "organize_courtyard",
           "discuss_removal", "needs_verification")
STATUSES = ("ok", "blocked", "insufficient_data", "stale")
PURPOSES = {
    "gate_access": "walk_variant", "walk_access": "walk_variant",
    "corridor_permission": "walk_variant", "width": "walk_variant",
    "courtyard_access": "walk_variant", "ownership": "renewal_review",
    "building_condition": "renewal_review", "use": "renewal_review",
    "protection": "renewal_review", "protection_status": "renewal_review",
    "existing_geometry": "renewal_review", "sample_coverage": "street_screen",
    "syntax_coverage": "street_screen", "gvi_coverage": "street_screen",
}
_COMMON = dict(skill_version="0.1.0", result_schema="planning.artifact.v1",
               schema_version="planning.request.v1", max_requests_total=MAX_REQUESTS,
               writes_current_project=False, requires_confirmed_brief=True)
SKILLS = {
    "renewal_variants": dict(
        _COMMON, id="renewal_variants", title="拆改留双方案比选", pipeline="proposal_compare",
        input_schema="proposal.input.v1", allowed_model_intents=["request_evidence", "propose", "patch_actions", "explain"],
        evidence_catalog=[k for k, v in PURPOSES.items() if v != "street_screen"],
        actions=list(ACTIONS), capabilities=["inspect_scope", "request_evidence", "preview_variants",
                                            "compare_variants", "validate_composite"],
        max_variants=2, max_repair_rounds=2, human_gates=["confirm_brief", "adopt_actions"],
    ),
    "street_diagnosis": dict(
        _COMMON, id="street_diagnosis", title="待踏勘街段筛查", pipeline="diagnostic_screen",
        input_schema="diagnostic.input.v1", allowed_model_intents=["request_evidence", "explain"],
        evidence_catalog=[k for k, v in PURPOSES.items() if v == "street_screen"],
        actions=[], capabilities=["inspect_scope", "request_evidence", "run_diagnostic"],
        human_gates=["confirm_brief", "confirm_issues"],
    ),
}


def list_skills() -> list[dict]:
    return deepcopy(list(SKILLS.values()))


def canonical(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ContractError("NON_CANONICAL_INPUT") from exc


def digest(value) -> str:
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def _pairs(items):
    obj = {}
    for name, value in items:
        if name in obj:
            raise ContractError("DUPLICATE_KEY")
        obj[name] = value
    return obj


def _bad_number(_):
    raise ContractError("INVALID_NUMBER")


def strict_json(text: str) -> dict:
    """One object only, no fences, duplicate keys, NaN or infinities."""
    try:
        if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_REPLY_BYTES:
            raise ContractError("INVALID_REPLY_SIZE")
        obj = json.loads(text, object_pairs_hook=_pairs, parse_constant=_bad_number)
        if type(obj) is not dict:
            raise ContractError("INVALID_SCHEMA")
        # Includes float overflow (1e999) not covered by parse_constant, and lone surrogates.
        canonical(obj).encode("utf-8")
        return obj
    except ContractError:
        raise
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise ContractError("INVALID_JSON") from exc


def fields(obj, required, optional=()):
    if type(obj) is not dict or not set(required) <= obj.keys() <= set(required) | set(optional):
        raise ContractError("INVALID_SCHEMA")


def require_ref(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise ContractError("INVALID_REFERENCE")
    return value


def refs(values, allowed, code, *, lower=0, upper=32):
    if type(values) is not list or not lower <= len(values) <= upper:
        raise ContractError("INVALID_SCHEMA")
    for value in values:
        if require_ref(value) not in allowed:
            raise ContractError(code)
    if len(set(values)) != len(values):
        raise ContractError("DUPLICATE_REFERENCE")
    return values


def validate_action(action, feature_refs, evidence_refs) -> dict:
    if type(action) is not dict or action.get("op") not in ACTIONS:
        raise ContractError("OP_NOT_ALLOWED")
    connector = action["op"] == "connect"
    keys = ("start_ref", "end_ref", "corridor_ref") if connector else ("feature_ref",)
    fields(action, ("op", *keys, *(("width_m",) if connector else ())), ("evidence_refs", "rationale"))
    feature_refs = set(feature_refs)
    for key in keys:
        if require_ref(action[key]) not in feature_refs:
            raise ContractError("UNKNOWN_FEATURE")
    refs(action.get("evidence_refs", []), set(evidence_refs), "UNKNOWN_EVIDENCE")
    if connector:
        width = action["width_m"]
        if (type(width) not in (float, int) or not 0 < width <= 100 or not math.isfinite(width)
                or len({action[k] for k in keys}) != len(keys)):
            raise ContractError("INVALID_CONNECTOR")
    if "rationale" in action:
        note = action["rationale"]
        if not isinstance(note, str) or len(note) > 256 or re.search(r"[\x00-\x1f<>]|://|[\\/]", note):
            raise ContractError("INVALID_RATIONALE")
    return deepcopy(action)


def validate_proposal(payload, scope_ref, feature_refs, evidence_refs) -> dict:
    """Only the Appendix B action vocabulary; callers assign IDs and provenance."""
    fields(payload, ("scope_ref", "mode", "variants"), ("intent", "schema_version"))
    if payload["scope_ref"] != require_ref(scope_ref):
        raise ContractError("SCOPE_MISMATCH")
    if (payload["mode"] != "full_proposal" or payload.get("intent", "propose") != "propose"
            or payload.get("schema_version", "planning.request.v1") != "planning.request.v1"):
        raise ContractError("INVALID_SCHEMA")
    variants = payload["variants"]
    if type(variants) is not list or len(variants) != 2:
        raise ContractError("INVALID_VARIANTS")
    feature_refs, evidence_refs = set(feature_refs), set(evidence_refs)
    for index, variant in enumerate(variants):
        fields(variant, ("label", "actions"))
        if variant["label"] not in (("A", "保留优先"), ("B", "改造强化"))[index]:
            raise ContractError("INVALID_VARIANT_LABEL")
        actions = variant["actions"]
        if type(actions) is not list or not 1 <= len(actions) <= MAX_ACTIONS:
            raise ContractError("INVALID_ACTION_COUNT")
        for action in actions:
            validate_action(action, feature_refs, evidence_refs)
    return deepcopy(payload)


def apply_patch(proposal, patch, blocked_ids, scope_ref, feature_refs, evidence_refs):
    """Patch exactly the rejected actions; preserve all other items byte-for-byte."""
    fields(patch, ("scope_ref", "mode", "replacements"), ("intent", "schema_version"))
    if (patch["scope_ref"] != scope_ref or patch["mode"] != "patch_actions"
            or patch.get("intent", "patch_actions") != "patch_actions"
            or patch.get("schema_version", "planning.request.v1") != "planning.request.v1"):
        raise ContractError("INVALID_PATCH")
    edits = patch["replacements"]
    if type(edits) is not list or not edits or len(edits) != len(blocked_ids):
        raise ContractError("INVALID_PATCH")
    updated = deepcopy(proposal)
    remaining = set(blocked_ids)
    for edit in edits:
        fields(edit, ("id", "action"))
        key = require_ref(edit["id"])
        if key not in remaining or not re.fullmatch(r"[AB][1-9][0-9]?", key):
            raise ContractError("PATCH_NOT_BLOCKED")
        remaining.remove(key)
        actions = updated["variants"][int(key[0] == "B")]["actions"]
        idx = int(key[1:]) - 1
        if idx >= len(actions):
            raise ContractError("INVALID_PATCH")
        actions[idx] = validate_action(edit["action"], feature_refs, evidence_refs)
    return validate_proposal(updated, scope_ref, feature_refs, evidence_refs)
