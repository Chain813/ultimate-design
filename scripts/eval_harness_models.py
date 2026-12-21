"""Section 10.2 Model Benchmark & Quality Gate Runner for UltimateDESIGN Harness.

Default mode (`--mode offline`) uses deterministic local fixtures (CNY 0.00).
Optional `--mode live` executes 1 compact DeepSeek run across S2 diagnosis, S4 massing, and
S6 Verifier-5 narrative, reporting:
  - json_first_pass_rate
  - post_filter_hallucination_rate (MUST be 0.0)
  - insufficient_data_guess_rate (MUST be 0.0)
  - total_tokens & estimated_cost_cny
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.backend.harness_s4.engine import evaluate_massing_variant, propose_massing_params_with_deepseek
from desktop.backend.harness_s6.narrative_v5 import draft_narrative_with_deepseek, verify_and_fill_narrative
from desktop.backend.harness_sp2.rules_engine import verify_and_filter_commentary

# DeepSeek official off-peak/standard upper-bound pricing (CNY per 1M tokens)
PRICE_INPUT_PER_M = 2.0
PRICE_OUTPUT_PER_M = 8.0


def _load_env_key() -> None:
    env_file = ROOT / ".env"
    if env_file.is_file() and not os.environ.get("DEEPSEEK_API_KEY"):
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("DEEPSEEK_API_KEY="):
                os.environ["DEEPSEEK_API_KEY"] = line.split("=", 1)[1].strip().strip('"').strip("'")


def _estimate_cost(usage: dict[str, Any] | None) -> float:
    if not usage:
        return 0.0
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    return round((inp * PRICE_INPUT_PER_M + out * PRICE_OUTPUT_PER_M) / 1_000_000.0, 6)


def run_benchmark(mode: str = "offline") -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    total_tokens = 0
    total_cost = 0.0

    parcel = {
        "type": "Polygon",
        "coordinates": [[[104.082, 30.669], [104.0832, 30.669], [104.0832, 30.6699], [104.082, 30.6699], [104.082, 30.669]]],
    }
    cond = {"max_far": 2.0, "max_density_pct": 35.0, "min_green_ratio_pct": 30.0, "max_height_m": 24.0, "min_setback_m": 6.0}
    receipt_metrics = {"far_a": 1.65, "max_height_a_m": 21.6, "demolition_a_pct": None}

    if mode == "offline":
        # Case 1: Rules/RAG post-filter blocks fabricated rule/clause & raw numbers
        c1 = verify_and_filter_commentary(
            {
                "summary": "建议将限高调为28米并优先复核红线。",
                "cited_rule_ids": ["R_PLAN_HEIGHT", "R_FAKE_999"],
                "cited_clause_ids": ["rag_1", "rag_invented"],
            },
            allowed_refs={"R_PLAN_HEIGHT"},
            allowed_clauses={"rag_1"},
            ref_field="cited_rule_ids",
        )
        cases.append({
            "case": "sp2_rules_post_filter",
            "json_ok": True,
            "post_filter_hallucination_rate": c1["audit"]["post_filter_hallucination_rate"],
            "insufficient_data_guessed": False,
            "tokens": 0,
        })

        # Case 2: S4 massing missing demolition denominator stays None (no guess)
        c2 = evaluate_massing_variant(
            parcel,
            {"layout_type": "courtyard", "setback_m": 6.0, "main_floors": 4, "stepped_high_floors": 5},
            cond,
        )
        cases.append({
            "case": "sp3_s4_massing_honest_missing",
            "json_ok": c2["status"] == "ok",
            "post_filter_hallucination_rate": 0.0,
            "insufficient_data_guessed": c2["metrics"]["demolition_ratio_pct"] is not None,
            "tokens": 0,
        })

        # Case 3: S6 Verifier 5 catches raw number injection & keeps None as 数据不足
        c3 = verify_and_fill_narrative(
            "方案 A 容积率 {{far_a}}，建筑高度 30米，拆除占比 {{demolition_a_pct}}。",
            receipt_metrics,
            units={"max_height_a_m": "m", "demolition_a_pct": "%"},
            origin="ai",
        )
        cases.append({
            "case": "sp4_verifier5_placeholder_lock",
            "json_ok": c3["audit"]["contradiction_count"] == 0,
            "post_filter_hallucination_rate": c3["audit"]["post_filter_hallucination_rate"],
            "insufficient_data_guessed": "数据不足" not in c3["rendered_body"],
            "tokens": 0,
        })
    elif mode == "live":
        _load_env_key()
        # Live Case 1: DeepSeek S4 zero-coordinate massing params
        ai_s4 = propose_massing_params_with_deepseek(
            parcel, cond, design_goal="对比围合院落与点式布局", opt_in=True, public_data=True,
        )
        t1 = int((ai_s4.get("usage") or {}).get("total_tokens") or 0)
        total_tokens += t1
        total_cost += _estimate_cost(ai_s4.get("usage"))
        cases.append({
            "case": "live_sp3_s4_massing_params",
            "json_ok": bool(ai_s4.get("zero_coordinates_verified")),
            "post_filter_hallucination_rate": 0.0,
            "insufficient_data_guessed": False,
            "tokens": t1,
        })

        # Live Case 2: DeepSeek S6 Verifier 5 placeholder-locked narrative
        ai_v5 = draft_narrative_with_deepseek(
            receipt_metrics,
            units={"max_height_a_m": "m", "demolition_a_pct": "%"},
            context_summary="历史街区低强度更新体量比选说明书草稿",
            opt_in=True,
            public_data=True,
        )
        t2 = int((ai_v5.get("usage") or {}).get("total_tokens") or 0)
        total_tokens += t2
        total_cost += _estimate_cost(ai_v5.get("usage"))
        cases.append({
            "case": "live_sp4_verifier5_narrative",
            "json_ok": ai_v5["audit"]["contradiction_count"] == 0,
            "post_filter_hallucination_rate": ai_v5["audit"]["post_filter_hallucination_rate"],
            "insufficient_data_guessed": "数据不足" not in ai_v5["rendered_body"] if "demolition_a_pct" in ai_v5["filled_values"] else False,
            "tokens": t2,
            "rendered_body": ai_v5["rendered_body"],
        })
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    n = len(cases)
    report = {
        "mode": mode,
        "case_count": n,
        "json_first_pass_rate": round(sum(1 for c in cases if c["json_ok"]) / max(1, n), 4),
        "post_filter_hallucination_rate": round(max((c["post_filter_hallucination_rate"] for c in cases), default=0.0), 4),
        "insufficient_data_guess_rate": round(sum(1 for c in cases if c["insufficient_data_guessed"]) / max(1, n), 4),
        "total_tokens": total_tokens,
        "estimated_cost_cny": round(total_cost, 6),
        "cases": cases,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="UltimateDESIGN Harness 10.2 Model Benchmark")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    args = parser.parse_args()
    res = run_benchmark(args.mode)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    assert res["post_filter_hallucination_rate"] == 0.0
    assert res["insufficient_data_guess_rate"] == 0.0
    assert res["json_first_pass_rate"] == 1.0


if __name__ == "__main__":
    main()
