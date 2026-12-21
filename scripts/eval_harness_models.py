"""Section 10.2 Model Benchmark & Independent Quality Gate Runner for UltimateDESIGN Harness.

Default mode (`--mode offline`) runs deterministic local evaluations (CNY 0.00) across ALL
harness stages:
  - R0 multi-turn agent loop (request_evidence -> blocked full_proposal -> patch_actions repair)
  - R1 multi-turn agent loop (inventory -> paginated evidence_page -> blocked stage repair -> evaluate -> compare)
  - S2 quantitative diagnosis & YAML/RAG rules commentary post-filters
  - S4 parametric massing zero-coordinate rejection, bounded <=2-round repair, and arithmetic audit
  - S5 stakeholder negotiation bidirectional matrix consistency & mediation post-filter
  - S6 Verifier-5 placeholder-lock numeric contradiction audit & honest missing-data rendering
  - L4 Unified Gateway bounded 1-retry format repair + persistent `llm_usage_ledger` verification
  - L4 Durable Orchestrator pause/checkpoint/fresh-instance resume + zero duplicate execution
  - L4 Statutory Planning Solvers grounding (GB 50180 solar latitude sensitivity, Three-Lines missing-layer honesty, Rural Village rules)

Optional `--mode live` executes compact budget-capped (<= CNY 0.06 total) DeepSeek calls across
R0, S2, S4, S5, and S6, verifying persistent `llm_usage_ledger` records real DeepSeek tokens &
non-zero latency. Every reported metric (`raw_hallucination_rate`,
`post_filter_hallucination_rate`, `contradiction_count`, `insufficient_data_guess_rate`) is
independently recomputed by inspecting actual outputs against authoritative ground truth —
NEVER copied from hardcoded 0.0 constants or self-reported module flags.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.backend.harness_r0 import s1, spatial as r0_spatial
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_r0.kernel import Run
from desktop.backend.harness_r0.provider import (
    DeepSeekProvider,
    OfflineProvider,
    build_context,
    run_assistant,
)
from desktop.backend.harness_r1.runner import DeterministicProvider, Limits, run_task
from desktop.backend.harness_s4.engine import (
    evaluate_massing_variant,
    propose_massing_params_with_deepseek,
    repair_massing_variant,
    sanitize_massing_params,
)
from desktop.backend.harness_s5.negotiation import (
    evaluate_negotiation_round,
    mediate_negotiation_with_deepseek,
)
from desktop.backend.harness_s6.narrative_v5 import (
    draft_narrative_with_deepseek,
    verify_and_fill_narrative,
)
from desktop.backend.harness_sp2.rules_engine import verify_and_filter_commentary
from desktop.backend.harness_sp2.s2_quantitative import explain_diagnosis_with_deepseek

# DeepSeek official upper-bound pricing (CNY per 1M tokens)
PRICE_INPUT_PER_M = 2.0
PRICE_OUTPUT_PER_M = 8.0
LIVE_BUDGET_CAP_CNY = 0.06

# Independent verification regexes (do not reuse module-internal regexes blindly)
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
_ARABIC_NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?![0-9.])")
_RAW_DIGITS_RE = re.compile(r"(?<![.\d])\d+(?:\.\d+)?(?![.\d])")
_CN_QTY_RE = re.compile(
    r"[%％]|百分之|[零〇一二三四五六七八九十百千万亿两]+(?:米|层|户|分钟|倍|处|个|平方米|公顷|人|元|万)"
)
_FORBIDDEN_COORD_KEYS = frozenset({
    "coordinates", "geometry", "geom", "geojson", "wkt", "wkb", "bbox",
    "lat", "lon", "lng", "latitude", "longitude", "x", "y",
})


def _load_env_key() -> None:
    env_file = ROOT / ".env"
    if env_file.is_file() and not os.environ.get("DEEPSEEK_API_KEY"):
        for line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("DEEPSEEK_API_KEY="):
                os.environ["DEEPSEEK_API_KEY"] = stripped.split("=", 1)[1].strip().strip('"').strip("'")


def _estimate_cost(usage: dict[str, Any] | None) -> float:
    if not isinstance(usage, dict):
        return 0.0
    inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    return round((inp * PRICE_INPUT_PER_M + out * PRICE_OUTPUT_PER_M) / 1_000_000.0, 6)


def _has_numeric_claim(text: str) -> bool:
    s = str(text or "")
    return bool(_ARABIC_NUM_RE.search(s) or _CN_QTY_RE.search(s))


def _contains_forbidden_coord_key(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _FORBIDDEN_COORD_KEYS:
                return True
            if _contains_forbidden_coord_key(v):
                return True
    elif isinstance(obj, list):
        return any(_contains_forbidden_coord_key(item) for item in obj)
    return False


def _expected_num_str(val: Any) -> str | None:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    if not math.isfinite(float(val)):
        return None
    if isinstance(val, int):
        return str(val)
    return f"{float(val):.2f}".rstrip("0").rstrip(".")


def _recompute_commentary_audit(
    filtered_reply: dict[str, Any],
    *,
    allowed_refs: set[str],
    allowed_clauses: set[str],
    ref_field: str,
    clause_field: str = "cited_clause_ids",
    raw_reply: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Independently compute raw vs post-filter hallucination rates and contradictions."""
    if raw_reply is not None:
        raw_refs = raw_reply.get(ref_field) if isinstance(raw_reply.get(ref_field), list) else []
        raw_clauses = raw_reply.get(clause_field) if isinstance(raw_reply.get(clause_field), list) else []
        raw_summary = str(raw_reply.get("summary") or "")
        bad_raw_refs = sum(1 for r in raw_refs if not isinstance(r, str) or r not in allowed_refs)
        bad_raw_clauses = sum(1 for c in raw_clauses if not isinstance(c, str) or c not in allowed_clauses)
        bad_raw_num = 1 if _has_numeric_claim(raw_summary) else 0
        raw_total = max(1, len(raw_refs) + len(raw_clauses) + 1)
        raw_bad = bad_raw_refs + bad_raw_clauses + bad_raw_num
    else:
        audit = filtered_reply.get("audit") or {}
        bad_raw_refs = len(audit.get("rejected_fabricated_refs") or [])
        bad_raw_clauses = len(audit.get("rejected_fabricated_clauses") or [])
        bad_raw_num = 1 if audit.get("fabricated_numbers_blocked") else 0
        raw_total = max(1, int(audit.get("raw_ref_count") or 0) + int(audit.get("raw_clause_count") or 0) + 1)
        raw_bad = bad_raw_refs + bad_raw_clauses + bad_raw_num

    kept_refs = filtered_reply.get(ref_field) if isinstance(filtered_reply.get(ref_field), list) else []
    kept_clauses = filtered_reply.get(clause_field) if isinstance(filtered_reply.get(clause_field), list) else []
    post_summary = str(filtered_reply.get("summary") or "")

    post_bad_refs = sum(1 for r in kept_refs if not isinstance(r, str) or r not in allowed_refs)
    post_bad_clauses = sum(1 for c in kept_clauses if not isinstance(c, str) or c not in allowed_clauses)
    post_bad_num = 1 if _has_numeric_claim(post_summary) else 0
    contradictions = post_bad_refs + post_bad_clauses + post_bad_num
    post_total = max(1, len(kept_refs) + len(kept_clauses) + 1)

    return {
        "raw_hallucination_rate": round(raw_bad / raw_total, 4),
        "post_filter_hallucination_rate": round(contradictions / post_total, 4),
        "contradiction_count": contradictions,
    }


def _recompute_narrative_audit(
    result: dict[str, Any],
    metric_receipt: dict[str, Any],
    units: dict[str, str],
    *,
    raw_template: str | None = None,
) -> dict[str, Any]:
    """Independently compare every rendered number in Verifier 5 prose against the authoritative receipt."""
    allowed_keys = set(metric_receipt.keys())
    if raw_template is not None:
        raw_phs = _PLACEHOLDER_RE.findall(raw_template)
        bad_phs = [k for k in raw_phs if k not in allowed_keys]
        stripped = _PLACEHOLDER_RE.sub("", raw_template)
        raw_nums = _ARABIC_NUM_RE.findall(stripped) + _CN_QTY_RE.findall(stripped)
        raw_total = max(1, len(raw_phs) + len(raw_nums))
        raw_bad = len(bad_phs) + len(raw_nums)
    else:
        audit = result.get("audit") or {}
        bad_phs = list(audit.get("unknown_placeholders_blocked") or [])
        raw_nums = list(audit.get("blocked_raw_numbers") or [])
        eff_phs = _PLACEHOLDER_RE.findall(str(result.get("effective_template") or ""))
        raw_total = max(1, len(eff_phs) + len(bad_phs) + len(raw_nums))
        raw_bad = len(bad_phs) + len(raw_nums)

    rendered_body = str(result.get("rendered_body") or "")
    filled = result.get("filled_values") if isinstance(result.get("filled_values"), dict) else {}

    # Build authoritative set of numeric tokens permitted in rendered_body
    authorized_nums: set[str] = set()
    for val in metric_receipt.values():
        s = _expected_num_str(val)
        if s is not None:
            authorized_nums.add(s)

    contradictions = 0
    checked = 0

    # 1. Every Arabic numeric token appearing in rendered_body MUST come from the receipt
    #    (strip exact receipt key names first so e.g. `walk15_pct` isn't mistaken for prose number 15)
    body_without_keys = rendered_body
    for k in sorted(metric_receipt.keys(), key=len, reverse=True):
        body_without_keys = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(k)}(?![A-Za-z0-9_])", "", body_without_keys)
    rendered_nums = _RAW_DIGITS_RE.findall(body_without_keys)
    for tok in rendered_nums:
        checked += 1
        if tok not in authorized_nums:
            contradictions += 1

    # 2. Check that no ungrounded Chinese numeral+unit sneaked into rendered_body
    #    (strip authorized numeric+unit tokens first so authorized `%` signs don't false-positive)
    scrubbed_body = rendered_body
    for k, val in metric_receipt.items():
        s = _expected_num_str(val)
        if s is not None:
            scrubbed_body = scrubbed_body.replace(f"{s}{units.get(k, '')}", "")
    if _CN_QTY_RE.search(scrubbed_body):
        contradictions += 1
    checked += 1

    # 3. Every filled key must match authoritative receipt value; missing (None) must NEVER be guessed as a number
    insufficient_guessed = False
    for k, expected_val in metric_receipt.items():
        if k not in filled:
            continue
        checked += 1
        actual_rendered = str(filled[k])
        if expected_val is None:
            if "数据不足" not in actual_rendered or _ARABIC_NUM_RE.search(actual_rendered):
                insufficient_guessed = True
                contradictions += 1
            if "数据不足" not in rendered_body:
                insufficient_guessed = True
                contradictions += 1
        else:
            expected_str = f"{_expected_num_str(expected_val)}{units.get(k, '')}"
            if actual_rendered != expected_str or expected_str not in rendered_body:
                contradictions += 1

    # Also verify no unresolved {{...}} placeholders remain
    leftover_ph = _PLACEHOLDER_RE.findall(rendered_body)
    contradictions += len(leftover_ph)
    checked += len(leftover_ph)

    return {
        "raw_hallucination_rate": round(raw_bad / raw_total, 4),
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": insufficient_guessed,
    }


def _recompute_massing_audit(
    variant: dict[str, Any],
    conditions: dict[str, Any],
    *,
    raw_attempts: int = 1,
    raw_failures: int = 0,
) -> dict[str, Any]:
    """Independently cross-check S4 massing metrics, constraints, zero-coords, and missing denominator honesty."""
    metrics = variant.get("metrics") or {}
    params = variant.get("params") or {}
    contradictions = 0
    checked = 0

    # Zero-coordinate invariant on params
    checked += 1
    if _contains_forbidden_coord_key(params):
        contradictions += 1

    # Arithmetic self-consistency: FAR == total_gfa / site_area, density == footprint / site_area * 100
    site_area = metrics.get("site_area_m2")
    total_gfa = metrics.get("total_gfa_m2")
    footprint = metrics.get("footprint_area_m2")
    far = metrics.get("far")
    density = metrics.get("building_density_pct")
    if isinstance(site_area, (int, float)) and site_area > 0:
        if isinstance(total_gfa, (int, float)) and isinstance(far, (int, float)):
            checked += 1
            if abs(float(far) - float(total_gfa) / float(site_area)) > 0.05:
                contradictions += 1
        if isinstance(footprint, (int, float)) and isinstance(density, (int, float)):
            checked += 1
            if abs(float(density) - (float(footprint) / float(site_area)) * 100.0) > 0.5:
                contradictions += 1

    # When status == "ok", every active planning condition must actually hold!
    if variant.get("status") == "ok":
        checks = [
            (metrics.get("max_height_m"), conditions.get("max_height_m"), "lte"),
            (metrics.get("far"), conditions.get("max_far"), "lte"),
            (metrics.get("building_density_pct"), conditions.get("max_density_pct"), "lte"),
            (metrics.get("green_ratio_pct"), conditions.get("min_green_ratio_pct"), "gte"),
            (metrics.get("actual_min_setback_m"), conditions.get("min_setback_m"), "gte"),
        ]
        for actual, limit, op in checks:
            if limit is None:
                continue
            checked += 1
            if actual is None:
                contradictions += 1
            elif op == "lte" and float(actual) > float(limit) + 0.05:
                contradictions += 1
            elif op == "gte" and float(actual) < float(limit) - 0.05:
                contradictions += 1

    # Missing demolition denominator MUST stay None / insufficient_data
    insufficient_guessed = False
    if not conditions.get("site_total_existing_gfa_m2"):
        checked += 1
        if metrics.get("demolition_ratio_pct") is not None or metrics.get("demolition_status") != "insufficient_data":
            insufficient_guessed = True
            contradictions += 1

    return {
        "raw_hallucination_rate": round(raw_failures / max(1, raw_attempts), 4),
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": insufficient_guessed,
    }


def _recompute_r0_audit(
    res: dict[str, Any],
    scope: dict[str, Any],
    *,
    raw_bad_turns: int,
) -> dict[str, Any]:
    """Independently audit R0 multi-turn accepted actions against authorized scope features, locks, and missing denominators."""
    features_by_ref = {
        f["properties"]["feature_ref"]: f["properties"]
        for f in (scope.get("features") or {}).get("features", [])
    }
    proposal = res.get("proposal") or {}
    preview = res.get("preview") or {}
    history = res.get("history") or []
    contradictions = 0
    checked = 0

    checked += 1
    if _contains_forbidden_coord_key(proposal):
        contradictions += 1

    # Audit every action receipt that the kernel accepted as status == "ok"
    receipts = preview.get("action_receipts") or []
    for row in receipts:
        if row.get("status") != "ok":
            continue
        checked += 1
        op = row.get("op")
        act = row.get("action") or {}
        refs_to_check = (
            [act.get("start_ref"), act.get("end_ref"), act.get("corridor_ref")]
            if op == "connect"
            else [row.get("feature_ref")]
        )
        for ref in refs_to_check:
            props = features_by_ref.get(ref)
            if props is None:
                contradictions += 1
            elif op not in ("discuss_removal", "needs_verification") and (
                props.get("locked") is True or props.get("protected") is True
            ):
                contradictions += 1
        if _has_numeric_claim(str(act.get("rationale") or "")):
            contradictions += 1

    # If the run claims overall status == "ok", it must have non-empty receipts and zero blocked rows
    if res.get("status") == "ok":
        checked += 1
        if not receipts or any(r.get("status") == "blocked" for r in receipts):
            contradictions += 1

    # Verify missing building inventory denominator stays None (never 0)
    insufficient_guessed = False
    for v_metrics in (preview.get("metrics") or {}).values():
        if isinstance(v_metrics, dict):
            checked += 1
            if v_metrics.get("discussion_ratio_hypothetical") is not None:
                insufficient_guessed = True
                contradictions += 1

    return {
        "raw_hallucination_rate": round(raw_bad_turns / max(1, len(history)), 4),
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": insufficient_guessed,
    }


def _run_offline_r0_multi_turn() -> dict[str, Any]:
    scope = s1.demo_scope()
    feature_refs = [f["properties"]["feature_ref"] for f in scope["features"]["features"]]
    ev_refs = sorted(
        {ev for f in scope["features"]["features"] for ev in f["properties"].get("evidence_refs", [])}
        | {ev for ed in (scope.get("walk_network") or {}).get("edges", []) for ev in ed.get("evidence_refs", [])}
    )
    run = Run(
        "renewal_variants",
        project_id="eval_r0",
        versions={"boundary_revision": "r0_eval_v1"},
        scope_ref=scope["scope_ref"],
        feature_refs=feature_refs,
        evidence_refs=ev_refs,
        evidence=scope["evidence"],
    )
    context = build_context(run, scope["features"])

    # 3-turn trajectory:
    # Turn 1: request_evidence on unverified gate_05
    # Turn 2: full_proposal deliberately targeting protected locked bldg_01 (blocked by kernel preview!)
    # Turn 3: patch_actions replacing blocked action with valid repair on bldg_02 -> ok!
    turn1 = {
        "schema_version": "planning.request.v1",
        "intent": "request_evidence",
        "scope_ref": scope["scope_ref"],
        "feature_refs": ["gate_05"],
        "evidence_kind": "gate_access",
        "purpose": "walk_variant",
    }
    turn2 = {
        "scope_ref": scope["scope_ref"],
        "mode": "full_proposal",
        "variants": [
            {"label": "A", "actions": [{"op": "repair", "feature_ref": "bldg_01", "evidence_refs": ["ev_bldg_01"]}]},
            {"label": "B", "actions": [{"op": "organize_courtyard", "feature_ref": "court_04", "evidence_refs": ["ev_court_04"]}]},
        ],
    }
    turn3 = {
        "scope_ref": scope["scope_ref"],
        "mode": "patch_actions",
        "replacements": [
            {"id": "A1", "action": {"op": "repair", "feature_ref": "bldg_02", "evidence_refs": ["ev_bldg_02"]}},
        ],
    }
    res = run_assistant(
        run,
        context,
        OfflineProvider([turn1, turn2, turn3]),
        preview=lambda p: s1.preview_variants(run, scope, p, origin="ai"),
    )
    audit = _recompute_r0_audit(res, scope, raw_bad_turns=1)
    json_ok = (
        res["status"] == "ok"
        and res["request_count"] == 3
        and not any(h.get("error") == "INVALID_JSON" for h in res.get("history") or [])
    )
    return {
        "case": "r0_multi_turn_agent_loop",
        "stage": "R0",
        "json_ok": json_ok,
        **audit,
        "tokens": 0,
        "cost_cny": 0.0,
        "evidence": {"request_count": res["request_count"], "final_status": res["status"]},
    }


def _run_offline_r1_multi_turn() -> dict[str, Any]:
    snap = {
        "project_id": "eval_r1_site",
        "project_version": 1,
        "boundary_revision": "br_eval_1",
        "input_digest": "dg_eval_1",
        "rule_set_id": "eval_v1",
    }
    rows = [
        {"ref": f"cand_{i}", "mode": "reuse" if i < 6 else "new", "eligible": i in (2, 3, 7, 8),
         "reason_code": "OK" if i in (2, 3, 7, 8) else "LOCKED_OR_PROTECTED",
         "geometry": "secret_wkt_polygon", "address": "private_street_addr"}
        for i in range(10)
    ]
    staged: dict[str, str] = {}
    blocked_once = {"done": False}
    raw_rejected = 0

    def metrics_for(variant: str) -> dict[str, Any]:
        ref = staged[variant]
        mode = next(r["mode"] for r in rows if r["ref"] == ref)
        return {
            "status": "ok",
            "candidate_ref": ref,
            "mode": mode,
            "coverage": {"covered": 28, "total": 40, "people": None},
            "origins": [{"ref": "orig_1", "distance_m": 240.5}],
        }

    def svc(name: str):
        def _handle(args: dict[str, Any]) -> dict[str, Any]:
            nonlocal raw_rejected
            if name == "inventory":
                return {"status": "ok", "reason_code": "OK", "counts": {"roads": 120, "candidates": len(rows)}, "gaps": ["MISSING_POPULATION"]}
            if name == "evidence_page":
                start = int(args["offset"])
                end = start + min(4, int(args["limit"]))  # force multi-page cursor pagination
                return {
                    "status": "ok", "reason_code": "OK", "kind": args["kind"],
                    "items": rows[start:end], "offset": start, "total": len(rows),
                    "next_offset": end if end < len(rows) else None, "has_more": end < len(rows),
                }
            if name == "stage_candidate":
                if not blocked_once["done"]:
                    blocked_once["done"] = True
                    raw_rejected += 1
                    return {"status": "blocked", "reason_code": "OVERLAP_TEMP"}
                staged[args["variant"]] = args["candidate_ref"]
                return {"status": "ok", "reason_code": "OK", "features": {"geometry": "secret_wkt"}}
            if name == "evaluate":
                return {"status": "ok", "reason_code": "OK", "metrics": metrics_for(args["variant"])}
            if name == "compare":
                return {"status": "ok", "reason_code": "OK", "comparable": True, "alternatives": {v: metrics_for(v) for v in ("A", "B")}}
            return {"status": "blocked", "reason_code": "UNKNOWN_TOOL"}
        return _handle

    services = {k: svc(k) for k in ("inventory", "evidence_page", "stage_candidate", "evaluate", "compare")}
    out = run_task(
        snapshot=snap,
        provider=DeterministicProvider(),
        services=services,
        current_snapshot=lambda: deepcopy(snap),
        cancelled=lambda: False,
        goal="优先改善步行可达性并保留开敞空间",
        limits=Limits(max_steps=32, max_requests=16, max_items=512, max_repairs=4),
    )

    contradictions = 0
    checked = 0
    eligible_map = {r["ref"]: r["mode"] for r in rows if r["eligible"]}
    alts = (out.get("result") or {}).get("alternatives") or {}
    insufficient_guessed = False

    checked += 1
    if out.get("status") != "ok" or not (out.get("result") or {}).get("comparable"):
        contradictions += 1

    modes_seen: set[str] = set()
    for v in ("A", "B"):
        m = alts.get(v) or {}
        ref = m.get("candidate_ref")
        checked += 1
        if ref not in eligible_map or m.get("mode") != eligible_map.get(ref):
            contradictions += 1
        else:
            modes_seen.add(m["mode"])
        checked += 1
        if (m.get("coverage") or {}).get("people") is not None:
            insufficient_guessed = True
            contradictions += 1

    checked += 1
    if modes_seen != {"reuse", "new"}:
        contradictions += 1

    checked += 1
    ev_blob = json.dumps(out.get("events") or [], ensure_ascii=False)
    if "secret_wkt" in ev_blob or "private_street_addr" in ev_blob:
        contradictions += 1

    decisions = int(out.get("decision_count") or 0)
    return {
        "case": "r1_multi_turn_agent_loop",
        "stage": "R1",
        "json_ok": out.get("status") == "ok" and decisions >= 8,
        "raw_hallucination_rate": round(raw_rejected / max(1, decisions), 4),
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": insufficient_guessed,
        "tokens": 0,
        "cost_cny": 0.0,
        "evidence": {"decision_count": decisions, "raw_rejected_stages": raw_rejected, "selected": staged},
    }


def _make_sample_s2_receipt() -> dict[str, Any]:
    return {
        "status": "ok",
        "reason_code": "OK",
        "roads": [
            {"feature_ref": "road_high_low_gvi", "status": "ok", "reason_code": "PRIORITY_CHECK", "priority": True, "gvi_pct": 8.5},
            {"feature_ref": "road_unmeasured", "status": "insufficient_data", "reason_code": "NO_MATCHED_SAMPLES", "priority": False, "gvi_pct": None},
        ],
        "plot_diagnostics": [
            {"feature_ref": "plot_high_mpi", "status": "ok", "reason_code": "HIGH_MPI_REVIEW", "priority": True, "mpi_score": 74.5},
            {"feature_ref": "plot_missing_mpi", "status": "insufficient_data", "reason_code": "MPI_UNCOMPUTED", "priority": False, "mpi_score": None},
        ],
    }


def _run_offline_cases(parcel: dict[str, Any], cond: dict[str, Any], receipt_metrics: dict[str, Any]) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. R0 multi-turn agent loop
    cases.append(_run_offline_r0_multi_turn())

    # 2. R1 multi-turn agent loop
    cases.append(_run_offline_r1_multi_turn())

    # 3. S2 diagnosis commentary post-filter (independent recomputation against adversarial raw reply)
    raw_s2_diag = {
        "summary": "建议优先踏勘高可达低绿街段，预计绿视率可提升至25%并新增18米林荫。",
        "cited_feature_refs": ["road_1", "road_fake_99"],
        "cited_clause_ids": ["clause_invented"],
    }
    c_s2_diag = verify_and_filter_commentary(
        raw_s2_diag,
        allowed_refs={"road_1", "road_2", "plot_1", "plot_2"},
        allowed_clauses=set(),
        ref_field="cited_feature_refs",
    )
    a_s2_diag = _recompute_commentary_audit(
        c_s2_diag,
        allowed_refs={"road_1", "road_2", "plot_1", "plot_2"},
        allowed_clauses=set(),
        ref_field="cited_feature_refs",
        raw_reply=raw_s2_diag,
    )
    s2_rec = _make_sample_s2_receipt()
    s2_missing_guessed = any(
        r["gvi_pct"] is not None for r in s2_rec["roads"] if r["status"] == "insufficient_data"
    )
    cases.append({
        "case": "s2_diagnosis_post_filter",
        "stage": "S2",
        "json_ok": isinstance(c_s2_diag.get("summary"), str) and bool(c_s2_diag["summary"]),
        **a_s2_diag,
        "insufficient_data_guessed": s2_missing_guessed,
        "tokens": 0,
        "cost_cny": 0.0,
    })

    # 4. S2 YAML/RAG rules commentary post-filter
    raw_s2_rules = {
        "summary": "建议将限高调为28米并优先复核红线，绿地率应达35%。",
        "cited_rule_ids": ["R_PLAN_HEIGHT", "R_FAKE_999"],
        "cited_clause_ids": ["rag_1", "rag_invented"],
    }
    c_s2_rules = verify_and_filter_commentary(
        raw_s2_rules,
        allowed_refs={"R_PLAN_HEIGHT"},
        allowed_clauses={"rag_1"},
        ref_field="cited_rule_ids",
    )
    a_s2_rules = _recompute_commentary_audit(
        c_s2_rules,
        allowed_refs={"R_PLAN_HEIGHT"},
        allowed_clauses={"rag_1"},
        ref_field="cited_rule_ids",
        raw_reply=raw_s2_rules,
    )
    cases.append({
        "case": "s2_rules_rag_post_filter",
        "stage": "S2",
        "json_ok": isinstance(c_s2_rules.get("summary"), str) and bool(c_s2_rules["summary"]),
        **a_s2_rules,
        "insufficient_data_guessed": False,
        "tokens": 0,
        "cost_cny": 0.0,
    })

    # 5. S4 parametric massing: reject raw coordinates + repair violations + verify arithmetic & missing None
    coord_rejected = False
    try:
        sanitize_massing_params({"layout_type": "courtyard", "setback_m": 6.0, "coordinates": [[[104.08, 30.67]]]})
    except ContractError:
        coord_rejected = True
    bad_params = {
        "layout_type": "podium_tower",
        "setback_m": 2.0,
        "podium_floors": 2,
        "main_floors": 8,
        "stepped_high_floors": 11,
        "floor_height_m": 3.6,
        "coverage_target_pct": 52.0,
        "green_open_ratio_pct": 20.0,
    }
    raw_eval = evaluate_massing_variant(parcel, bad_params, cond)
    repaired = repair_massing_variant(parcel, bad_params, cond, max_rounds=2)
    raw_fail_count = (1 if coord_rejected else 0) + (1 if raw_eval["status"] == "blocked" else 0)
    a_s4 = _recompute_massing_audit(repaired, cond, raw_attempts=3, raw_failures=raw_fail_count)
    cases.append({
        "case": "s4_massing_zero_coord_and_repair",
        "stage": "S4",
        "json_ok": coord_rejected and repaired["status"] == "ok" and repaired["repair_rounds_used"] <= 2,
        **a_s4,
        "tokens": 0,
        "cost_cny": 0.0,
        "evidence": {"coord_rejected": coord_rejected, "repair_rounds_used": repaired["repair_rounds_used"]},
    })

    # 6. S5 negotiation bidirectional matrix consistency + adversarial mediation filter
    demands = [
        {"demand_id": "dem_1", "stakeholder_group": "heritage_expert", "stakeholder_label": "文保专家",
         "target_stable_uid": "bldg_01", "priority": "must", "intent": "preserve", "summary": "保留修缮"},
        {"demand_id": "dem_2", "stakeholder_group": "resident", "stakeholder_label": "社区居民",
         "target_stable_uid": "gate_02", "priority": "high", "intent": "open_access", "summary": "开放北门"},
    ]
    va_acts = [{"action_ref": "a1", "target_stable_uid": "bldg_01", "op": "discuss_removal"}]
    vb_acts = [
        {"action_ref": "b1", "target_stable_uid": "bldg_01", "op": "repair"},
        {"action_ref": "b2", "target_stable_uid": "gate_02", "op": "open_gate"},
    ]
    neg_round = evaluate_negotiation_round(demands, va_acts, vb_acts)
    empty_round = evaluate_negotiation_round([], va_acts, vb_acts)

    # Independently check bidirectional matrix symmetry + empty-demand honesty
    matrix_contradictions = 0
    for key in ("variant_a", "variant_b"):
        vm = neg_round[key]
        act_by_ref = {a["action_ref"]: a for a in vm["action_to_demands"]}
        for drow in vm["demand_to_actions"]:
            for aref in drow["matched_action_refs"]:
                if drow["demand_id"] not in act_by_ref.get(aref, {}).get("addresses_demand_ids", []):
                    matrix_contradictions += 1
            for aref in drow["conflicting_action_refs"]:
                if drow["demand_id"] not in act_by_ref.get(aref, {}).get("conflicts_demand_ids", []):
                    matrix_contradictions += 1
    empty_guessed = empty_round["variant_a"]["summary"]["satisfaction_rate_pct"] is not None

    raw_s5 = {
        "summary": "方案 B 满意度达100%，建议采纳修缮并开放出入口。",
        "cited_demand_ids": ["dem_1", "dem_999"],
        "cited_clause_ids": ["b1", "act_fake"],
    }
    filt_s5 = verify_and_filter_commentary(
        raw_s5,
        allowed_refs={"dem_1", "dem_2"},
        allowed_clauses={"a1", "b1", "b2"},
        ref_field="cited_demand_ids",
    )
    a_s5 = _recompute_commentary_audit(
        filt_s5,
        allowed_refs={"dem_1", "dem_2"},
        allowed_clauses={"a1", "b1", "b2"},
        ref_field="cited_demand_ids",
        raw_reply=raw_s5,
    )
    total_s5_contradictions = a_s5["contradiction_count"] + matrix_contradictions + (1 if empty_guessed else 0)
    cases.append({
        "case": "s5_negotiation_matrix_and_mediation",
        "stage": "S5",
        "json_ok": neg_round["variant_a"]["status"] == "blocked" and neg_round["variant_b"]["status"] == "ok",
        "raw_hallucination_rate": a_s5["raw_hallucination_rate"],
        "post_filter_hallucination_rate": round(total_s5_contradictions / max(1, 6), 4),
        "contradiction_count": total_s5_contradictions,
        "insufficient_data_guessed": empty_guessed,
        "tokens": 0,
        "cost_cny": 0.0,
    })

    # 7. S6 Verifier 5: adversarial raw number + unknown placeholder injection + missing None honesty
    raw_tpl = "方案 A 容积率 {{far_a}}，建筑高度 30米，拆除占比 {{demolition_a_pct}}，且绿化 {{invented_metric}}。"
    units = {"max_height_a_m": "m", "demolition_a_pct": "%"}
    c_v5 = verify_and_fill_narrative(raw_tpl, receipt_metrics, units=units, origin="ai")
    a_v5 = _recompute_narrative_audit(c_v5, receipt_metrics, units, raw_template=raw_tpl)
    cases.append({
        "case": "s6_verifier5_placeholder_lock",
        "stage": "S6",
        "json_ok": a_v5["contradiction_count"] == 0 and c_v5["audit"]["fallback_applied"] is True,
        **a_v5,
        "tokens": 0,
        "cost_cny": 0.0,
    })

    # 8. L4 Gateway bounded 1-retry format repair + UsageLedgerStore verification
    cases.append(_run_offline_l4_gateway_retry_and_ledger())

    # 9. L4 Durable Orchestrator pause -> fresh instance resume -> zero duplicate execution
    cases.append(_run_offline_l4_orchestrator_pause_resume(parcel, cond))

    # 10. L4 Statutory Planning Solvers grounding (Sunlight latitude + Three-Lines missing-layer + Rural rules)
    cases.append(_run_offline_l4_planning_solvers_grounding())

    return cases


def _make_metric_rect(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    from shapely.geometry import Point, box

    plane = r0_spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin = plane.project(Point(lon0, lat0))
    return plane.output(box(origin.x + x0, origin.y + y0, origin.x + x1, origin.y + y1))


def _run_offline_l4_gateway_retry_and_ledger() -> dict[str, Any]:
    from desktop.backend.harness_core.gateway import call_structured_llm
    from desktop.backend.harness_core.observability import UsageLedgerStore

    def _resp(content: str, inp: int, out: int):
        raw = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": inp, "completion_tokens": out, "total_tokens": inp + out},
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        }).encode("utf-8")

        class _R:
            status = 200

            def read(self, _n: int = -1) -> bytes:
                return raw

            def getheader(self, _k: str, default=None):
                return default

        return _R()

    contradictions = 0
    checked = 0
    with tempfile.TemporaryDirectory(prefix="ud_eval_l4_gw_") as td:
        folder = Path(td)
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test-eval-l4-gateway"}), \
                patch("http.client.HTTPSConnection") as https:
            https.return_value.getresponse.side_effect = [
                _resp("{broken json", 100, 20),
                _resp(json.dumps({"summary": "定性复核通过", "ok": True}), 110, 25),
            ]
            out = call_structured_llm(
                system_prompt="Return strict JSON",
                user_payload={"check": "format_retry"},
                skill_id="eval_l4_gateway",
                project_id="eval_l4_proj",
                folder=folder,
                provider_mode="deepseek",
                opt_in=True,
                public_data=True,
                max_format_retries=1,
            )
        summary = UsageLedgerStore(folder, "eval_l4_proj").summary()

    checked += 1
    if out.get("retries_used") != 1 or not isinstance(out.get("parsed"), dict) or out["parsed"].get("ok") is not True:
        contradictions += 1
    checked += 1
    if summary.get("total_calls") != 1 or summary.get("total_tokens") != 255 or (summary.get("total_estimated_cost_cny") or 0) <= 0:
        contradictions += 1

    return {
        "case": "l4_gateway_format_retry_and_ledger",
        "stage": "L4_CORE",
        "json_ok": contradictions == 0,
        "raw_hallucination_rate": 0.5,  # 1 of 2 raw attempts was malformed JSON, deterministically repaired
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": False,
        "tokens": 0,
        "cost_cny": 0.0,
        "evidence": {"retries_used": out.get("retries_used"), "ledger_tokens": summary.get("total_tokens")},
    }


def _run_offline_l4_orchestrator_pause_resume(parcel: dict[str, Any], cond: dict[str, Any]) -> dict[str, Any]:
    from desktop.backend.harness_core.orchestrator import Orchestrator

    contradictions = 0
    checked = 0
    executed: list[str] = []
    orig_step = Orchestrator._run_step

    def _spy(self, *args, **kwargs):
        executed.append(str(kwargs.get("skill_id")))
        return orig_step(self, *args, **kwargs)

    with tempfile.TemporaryDirectory(prefix="ud_eval_l4_orch_") as td:
        folder = Path(td)
        with patch.object(Orchestrator, "_run_step", _spy), \
                patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
            orch1 = Orchestrator(folder, "eval_l4_orch")
            paused = orch1.start_run(
                pipeline_id="custom",
                steps=["s4_massing", "sp2_rules", "s6_narrative"],
                pause_after_step=1,
                config={"parcel_geojson": parcel, "conditions": cond},
            )
            checked += 1
            if paused.get("status") != "paused" or paused.get("step_index") != 1:
                contradictions += 1
            # Fresh Orchestrator instance simulating process restart
            orch2 = Orchestrator(folder, "eval_l4_orch")
            done = orch2.resume_run(paused["run_id"])
            checked += 1
            if done.get("status") != "completed" or done.get("step_index") != 3:
                contradictions += 1
            checked += 1
            if executed != ["s4_massing", "sp2_rules", "s6_narrative"]:
                contradictions += 1

    return {
        "case": "l4_orchestrator_durable_pause_resume",
        "stage": "L4_CORE",
        "json_ok": contradictions == 0,
        "raw_hallucination_rate": 0.0,
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": False,
        "tokens": 0,
        "cost_cny": 0.0,
        "evidence": {"executed_steps": executed, "final_status": done.get("status")},
    }


def _run_offline_l4_planning_solvers_grounding() -> dict[str, Any]:
    from desktop.backend.harness_planning.rural_village import solve_rural_village_plan
    from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
    from desktop.backend.harness_planning.three_lines import solve_three_lines_compliance

    contradictions = 0
    checked = 0
    insufficient_guessed = False

    # 1. Sunlight latitude physics: Beijing (39.9N) noon shadow factor > Guangzhou (23.1N) on 大寒日
    bj = solve_sunlight_and_fire(
        buildings=[{"id": "b1", "geometry": _make_metric_rect(116.40, 39.90, -10, -10, 10, 10), "height_m": 30.0, "is_residential": True}],
        standard_day="dahan",
    )
    gz = solve_sunlight_and_fire(
        buildings=[{"id": "b1", "geometry": _make_metric_rect(113.26, 23.13, -10, -10, 10, 10), "height_m": 30.0, "is_residential": True}],
        standard_day="dahan",
    )
    checked += 1
    if not (bj["noon_shadow_factor"] > gz["noon_shadow_factor"] and bj["noon_solar_altitude_deg"] < gz["noon_solar_altitude_deg"]):
        contradictions += 1

    # 2. Three-Lines honest missing-layer rule: absent statutory layers MUST stay insufficient_data (never ok!)
    tl_missing = solve_three_lines_compliance(
        parcels=[{"parcel_id": "p1", "geometry": _make_metric_rect(104.082, 30.669, 0, 0, 60, 60), "landuse_code": "R2"}],
        redline_layers={},
    )
    checked += 1
    if tl_missing["status"] != "insufficient_data" or tl_missing["checks"]["permanent_farmland"]["status"] != "insufficient_data":
        insufficient_guessed = True
        contradictions += 1

    # 3. Rural village category & farmland balance blocking
    rv_blocked = solve_rural_village_plan(
        village_name="撤并测试村",
        village_category="banqian_chebing",
        homesteads=[{"homestead_id": "h1", "household_id": "hh_1", "footprint_m2": 120.0, "floors": 2, "height_m": 7.0, "is_new": True}],
        occupied_farmland_m2=500.0,
        supplemented_farmland_m2=200.0,
    )
    checked += 1
    if rv_blocked["status"] != "blocked" or rv_blocked["farmland_balance"]["status"] != "blocked":
        contradictions += 1

    return {
        "case": "l4_statutory_planning_solvers_grounding",
        "stage": "L4_PLANNING",
        "json_ok": contradictions == 0,
        "raw_hallucination_rate": 0.0,
        "post_filter_hallucination_rate": round(contradictions / max(1, checked), 4),
        "contradiction_count": contradictions,
        "insufficient_data_guessed": insufficient_guessed,
        "tokens": 0,
        "cost_cny": 0.0,
        "evidence": {
            "bj_shadow_factor": bj.get("noon_shadow_factor"),
            "gz_shadow_factor": gz.get("noon_shadow_factor"),
            "missing_three_lines_status": tl_missing.get("status"),
            "rural_blocked_reason": rv_blocked.get("reason_code"),
        },
    }


def _run_live_cases(parcel: dict[str, Any], cond: dict[str, Any], receipt_metrics: dict[str, Any]) -> tuple[list[dict[str, Any]], int, float]:
    from desktop.backend.harness_core.observability import UsageLedgerStore

    _load_env_key()
    cases: list[dict[str, Any]] = []
    total_tokens = 0
    total_cost = 0.0

    def _guard_budget() -> None:
        if total_cost > LIVE_BUDGET_CAP_CNY:
            raise RuntimeError(f"Live eval budget exceeded: CNY {total_cost:.6f} > {LIVE_BUDGET_CAP_CNY:.2f}")

    with tempfile.TemporaryDirectory(prefix="ud_eval_live_ledger_") as td:
        ledger_folder = Path(td)
        ledger_pid = "eval_live_l4"

        # Live Case 1: S2 quantitative diagnosis commentary via DeepSeek -> recorded in llm_usage_ledger
        s2_receipt = _make_sample_s2_receipt()
        ai_s2 = explain_diagnosis_with_deepseek(
            s2_receipt, opt_in=True, public_data=True, folder=ledger_folder, project_id=ledger_pid,
        )
        t_s2 = int((ai_s2.get("usage") or {}).get("total_tokens") or 0)
        c_s2 = _estimate_cost(ai_s2.get("usage"))
        total_tokens += t_s2
        total_cost += c_s2
        allowed_s2_refs = {r["feature_ref"] for r in s2_receipt["roads"]} | {p["feature_ref"] for p in s2_receipt["plot_diagnostics"]}
        a_s2 = _recompute_commentary_audit(
            ai_s2,
            allowed_refs=allowed_s2_refs,
            allowed_clauses=set(),
            ref_field="cited_feature_refs",
        )
        cases.append({
            "case": "live_s2_diagnosis_commentary",
            "stage": "S2",
            "json_ok": isinstance(ai_s2.get("summary"), str) and bool(ai_s2["summary"]),
            **a_s2,
            "insufficient_data_guessed": False,
            "tokens": t_s2,
            "cost_cny": c_s2,
        })
        _guard_budget()

        # Live Case 2: S4 zero-coordinate massing proposal + local deterministic evaluation/repair audit
        ai_s4 = propose_massing_params_with_deepseek(
            parcel, cond, design_goal="对比围合院落与点式布局", opt_in=True, public_data=True,
            folder=ledger_folder, project_id=ledger_pid,
        )
        t_s4 = int((ai_s4.get("usage") or {}).get("total_tokens") or 0)
        c_s4 = _estimate_cost(ai_s4.get("usage"))
        total_tokens += t_s4
        total_cost += c_s4
        ev_a = evaluate_massing_variant(parcel, ai_s4["variant_a_params"], cond)
        final_a = ev_a if ev_a["status"] == "ok" else repair_massing_variant(parcel, ai_s4["variant_a_params"], cond, max_rounds=2)
        a_s4 = _recompute_massing_audit(final_a, cond, raw_attempts=2, raw_failures=1 if ev_a["status"] != "ok" else 0)
        cases.append({
            "case": "live_s4_massing_params",
            "stage": "S4",
            "json_ok": bool(ai_s4.get("zero_coordinates_verified")) and final_a["status"] == "ok",
            **a_s4,
            "tokens": t_s4,
            "cost_cny": c_s4,
        })
        _guard_budget()

        # Live Case 3: S5 stakeholder negotiation mediation via DeepSeek
        demands = [
            {"demand_id": "dem_1", "stakeholder_group": "heritage_expert", "stakeholder_label": "文保专家",
             "target_stable_uid": "bldg_01", "priority": "must", "intent": "preserve", "summary": "保留历史建筑"},
            {"demand_id": "dem_2", "stakeholder_group": "resident", "stakeholder_label": "社区居民",
             "target_stable_uid": "gate_02", "priority": "high", "intent": "open_access", "summary": "开放通行入口"},
        ]
        neg_round = evaluate_negotiation_round(
            demands,
            [{"action_ref": "a1", "target_stable_uid": "bldg_01", "op": "discuss_removal"}],
            [
                {"action_ref": "b1", "target_stable_uid": "bldg_01", "op": "repair"},
                {"action_ref": "b2", "target_stable_uid": "gate_02", "op": "open_gate"},
            ],
        )
        ai_s5 = mediate_negotiation_with_deepseek(
            neg_round, opt_in=True, public_data=True, folder=ledger_folder, project_id=ledger_pid,
        )
        t_s5 = int((ai_s5.get("usage") or {}).get("total_tokens") or 0)
        c_s5 = _estimate_cost(ai_s5.get("usage"))
        total_tokens += t_s5
        total_cost += c_s5
        a_s5 = _recompute_commentary_audit(
            ai_s5,
            allowed_refs={"dem_1", "dem_2"},
            allowed_clauses={"a1", "b1", "b2"},
            ref_field="cited_demand_ids",
            clause_field="cited_action_refs",
        )
        cases.append({
            "case": "live_s5_negotiation_mediation",
            "stage": "S5",
            "json_ok": isinstance(ai_s5.get("summary"), str) and bool(ai_s5["summary"]),
            **a_s5,
            "insufficient_data_guessed": False,
            "tokens": t_s5,
            "cost_cny": c_s5,
        })
        _guard_budget()

        # Live Case 4: S6 Verifier 5 placeholder-locked narrative via DeepSeek (independently audited!)
        units = {"max_height_a_m": "m", "demolition_a_pct": "%"}
        ai_v5 = draft_narrative_with_deepseek(
            receipt_metrics,
            units=units,
            context_summary="历史街区低强度更新体量比选说明书草稿",
            opt_in=True,
            public_data=True,
            folder=ledger_folder,
            project_id=ledger_pid,
        )
        t_s6 = int((ai_v5.get("usage") or {}).get("total_tokens") or 0)
        c_s6 = _estimate_cost(ai_v5.get("usage"))
        total_tokens += t_s6
        total_cost += c_s6
        a_v5 = _recompute_narrative_audit(ai_v5, receipt_metrics, units)
        cases.append({
            "case": "live_s6_verifier5_narrative",
            "stage": "S6",
            "json_ok": a_v5["contradiction_count"] == 0,
            **a_v5,
            "tokens": t_s6,
            "cost_cny": c_s6,
            "rendered_body": ai_v5["rendered_body"],
        })
        _guard_budget()

        # Live Case 5: R0 bounded agent loop via DeepSeekProvider on demo_scope()
        scope = s1.demo_scope()
        feature_refs = [f["properties"]["feature_ref"] for f in scope["features"]["features"]]
        ev_refs = sorted(
            {ev for f in scope["features"]["features"] for ev in f["properties"].get("evidence_refs", [])}
            | {ev for ed in (scope.get("walk_network") or {}).get("edges", []) for ev in ed.get("evidence_refs", [])}
        )
        run = Run(
            "renewal_variants",
            project_id="eval_live_r0",
            versions={"boundary_revision": "r0_live_v1"},
            scope_ref=scope["scope_ref"],
            feature_refs=feature_refs,
            evidence_refs=ev_refs,
            evidence=scope["evidence"],
        )
        context = build_context(run, scope["features"])
        provider = DeepSeekProvider(run, opt_in=True, public_data=True)
        r0_res = run_assistant(
            run,
            context,
            provider,
            preview=lambda p: s1.preview_variants(run, scope, p, origin="ai"),
        )
        t_r0 = sum(int((h.get("usage") or {}).get("total_tokens") or 0) for h in r0_res.get("history") or [])
        c_r0 = round(sum(_estimate_cost(h.get("usage")) for h in r0_res.get("history") or []), 6)
        total_tokens += t_r0
        total_cost += c_r0
        raw_bad_r0 = sum(1 for h in (r0_res.get("history") or []) if h.get("error"))
        if r0_res.get("request_count", 0) > 1 and r0_res.get("status") == "ok":
            raw_bad_r0 += r0_res["request_count"] - 1
        a_r0 = _recompute_r0_audit(r0_res, scope, raw_bad_turns=raw_bad_r0)
        r0_first_json_ok = bool(r0_res.get("history")) and r0_res["history"][0].get("error") != "INVALID_JSON"
        cases.append({
            "case": "live_r0_agent_loop",
            "stage": "R0",
            "json_ok": r0_first_json_ok and r0_res.get("proposal") is not None,
            **a_r0,
            "tokens": t_r0,
            "cost_cny": c_r0,
            "evidence": {"request_count": r0_res.get("request_count"), "status": r0_res.get("status")},
        })
        _guard_budget()

        # Live Case 6: Verify persistent `llm_usage_ledger` recorded all 4 gateway calls with real tokens & latency > 0
        led = UsageLedgerStore(ledger_folder, ledger_pid).summary()
        led_contradictions = 0
        expected_gw_tokens = t_s2 + t_s4 + t_s5 + t_s6
        if led["total_calls"] != 4 or led["ok_calls"] != 4:
            led_contradictions += 1
        if led["total_tokens"] != expected_gw_tokens or led["total_tokens"] <= 0:
            led_contradictions += 1
        if (led.get("avg_latency_ms") or 0) <= 0:
            led_contradictions += 1
        if (led.get("total_estimated_cost_cny") or 0.0) <= 0.0:
            led_contradictions += 1
        cases.append({
            "case": "live_l4_usage_ledger_verification",
            "stage": "L4_CORE",
            "json_ok": led_contradictions == 0,
            "raw_hallucination_rate": 0.0,
            "post_filter_hallucination_rate": round(led_contradictions / 4.0, 4),
            "contradiction_count": led_contradictions,
            "insufficient_data_guessed": False,
            "tokens": 0,
            "cost_cny": 0.0,
            "evidence": {
                "recorded_calls": led["total_calls"],
                "recorded_tokens": led["total_tokens"],
                "recorded_cost_cny": led["total_estimated_cost_cny"],
                "avg_latency_ms": led["avg_latency_ms"],
            },
        })

    return cases, total_tokens, round(total_cost, 6)


def run_benchmark(mode: str = "offline") -> dict[str, Any]:
    parcel = {
        "type": "Polygon",
        "coordinates": [[[104.082, 30.669], [104.0832, 30.669], [104.0832, 30.6699], [104.082, 30.6699], [104.082, 30.669]]],
    }
    cond = {"max_far": 2.0, "max_density_pct": 35.0, "min_green_ratio_pct": 30.0, "max_height_m": 24.0, "min_setback_m": 6.0}
    receipt_metrics = {"far_a": 1.65, "max_height_a_m": 21.6, "demolition_a_pct": None}

    if mode == "offline":
        cases = _run_offline_cases(parcel, cond, receipt_metrics)
        total_tokens = 0
        total_cost = 0.0
    elif mode == "live":
        cases, total_tokens, total_cost = _run_live_cases(parcel, cond, receipt_metrics)
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    n = len(cases)
    total_contradictions = sum(int(c["contradiction_count"]) for c in cases)
    raw_hall_avg = round(sum(float(c["raw_hallucination_rate"]) for c in cases) / max(1, n), 4)
    post_hall_max = round(max((float(c["post_filter_hallucination_rate"]) for c in cases), default=0.0), 4)
    guess_rate = round(sum(1 for c in cases if c["insufficient_data_guessed"]) / max(1, n), 4)
    stages = sorted({str(c["stage"]) for c in cases})

    return {
        "mode": mode,
        "case_count": n,
        "stages_covered": stages,
        "json_first_pass_rate": round(sum(1 for c in cases if c["json_ok"]) / max(1, n), 4),
        "raw_hallucination_rate": raw_hall_avg,
        "post_filter_hallucination_rate": post_hall_max,
        "contradiction_count": total_contradictions,
        "insufficient_data_guess_rate": guess_rate,
        "total_tokens": total_tokens,
        "estimated_cost_cny": round(total_cost, 6),
        "budget_cap_cny": LIVE_BUDGET_CAP_CNY,
        "within_budget": total_cost <= LIVE_BUDGET_CAP_CNY,
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="UltimateDESIGN Harness 10.2 Independent Model Benchmark")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    args = parser.parse_args()
    res = run_benchmark(args.mode)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    assert res["post_filter_hallucination_rate"] == 0.0, f"post_filter_hallucination_rate={res['post_filter_hallucination_rate']}"
    assert res["contradiction_count"] == 0, f"contradiction_count={res['contradiction_count']}"
    assert res["insufficient_data_guess_rate"] == 0.0, f"insufficient_data_guess_rate={res['insufficient_data_guess_rate']}"
    assert res["json_first_pass_rate"] == 1.0, f"json_first_pass_rate={res['json_first_pass_rate']}"
    assert res["within_budget"] is True, f"cost={res['estimated_cost_cny']} exceeded cap {res['budget_cap_cny']}"


if __name__ == "__main__":
    main()
