"""Offline tests for SP2 YAML rule base, RAG-grounded compliance checker, and 0-hallucination filter."""
from __future__ import annotations

import json
import os
from unittest.mock import patch

import pytest

from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_sp2.rules_engine import (
    LEGAL_DISCLAIMER,
    evaluate_rules_and_rag,
    explain_rules_with_deepseek,
    load_rules_catalog,
    verify_and_filter_commentary,
)


def test_yaml_rules_catalog_loads_all_core_rules():
    cat = load_rules_catalog()
    assert cat["ruleset_rev"] == "sp2-rules.v1"
    assert LEGAL_DISCLAIMER in cat["disclaimer"]
    ids = {r["rule_id"] for r in cat["rules"]}
    for expected in (
        "R_PLAN_FAR",
        "R_PLAN_DENSITY",
        "R_PLAN_HEIGHT",
        "R_PLAN_GREEN",
        "R_PLAN_SETBACK",
        "R_RENEWAL_DEMO_20",
        "R_HERITAGE_LOCK",
        "R_WALK_15MIN",
        "R_UD_GUIDELINE_TDT1065",
        "R_SUNLIGHT_FIRE_STRUCT",
    ):
        assert expected in ids


def test_rules_evaluation_determinism_missing_never_zero_and_rag_grounding():
    fake_rag = [
        (0.92, "历史文化街区核心保护范围内不得大拆大建，拆除比例原则上不超过20%。", "国发〔2026〕12号"),
        (0.81, "居住区绿地率应符合控规及GB 50180标准。", "GB 50180-2018"),
    ]
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=fake_rag):
        res = evaluate_rules_and_rag(
            None,
            "proj_x",
            skill_id="renewal_variants",
            metrics={
                "far": 2.4,
                "height_m": 28.0,
                "discussion_removal_ratio_pct": 25.0,
                "protected_conflict_count": 0,
            },
            planning_conditions={"max_far": 2.5, "max_height_m": 24.0},
            top_k=5,
        )
    assert res["status"] == "blocked"
    assert res["disclaimer"] == LEGAL_DISCLAIMER
    by_id = {r["rule_id"]: r for r in res["rule_results"]}
    assert by_id["R_PLAN_FAR"]["status"] == "ok"
    assert by_id["R_PLAN_FAR"]["delta"] == -0.1
    assert by_id["R_PLAN_HEIGHT"]["status"] == "blocked"
    assert by_id["R_PLAN_HEIGHT"]["delta"] == 4.0
    assert by_id["R_RENEWAL_DEMO_20"]["status"] == "blocked"
    assert by_id["R_RENEWAL_DEMO_20"]["delta"] == 5.0
    assert by_id["R_HERITAGE_LOCK"]["status"] == "ok"
    # Unsupplied metrics/conditions stay insufficient_data, never substituted with 0!
    assert by_id["R_PLAN_DENSITY"]["status"] == "insufficient_data"
    assert by_id["R_PLAN_DENSITY"]["measured_value"] is None
    assert by_id["R_SUNLIGHT_FIRE_STRUCT"]["status"] == "insufficient_data"
    # Grounded RAG clauses preserved verbatim
    assert res["retrieval_status"] == "matched"
    assert len(res["retrieved_clauses"]) == 2
    assert res["retrieved_clauses"][0]["source"] == "国发〔2026〕12号"


def test_zero_hallucination_post_filter_strips_fabricated_refs_clauses_and_numbers():
    filtered = verify_and_filter_commentary(
        {
            "summary": "建议将容积率提高到 3.5 并拆掉 80% 建筑。",
            "cited_rule_ids": ["R_PLAN_FAR", "R_FABRICATED_999"],
            "cited_clause_ids": ["rag_real_1", "clause_invented_42"],
        },
        allowed_refs={"R_PLAN_FAR", "R_PLAN_HEIGHT"},
        allowed_clauses={"rag_real_1"},
        ref_field="cited_rule_ids",
    )
    assert filtered["cited_rule_ids"] == ["R_PLAN_FAR"]
    assert filtered["cited_clause_ids"] == ["rag_real_1"]
    assert filtered["audit"]["rejected_fabricated_refs"] == ["R_FABRICATED_999"]
    assert filtered["audit"]["rejected_fabricated_clauses"] == ["clause_invented_42"]
    assert filtered["audit"]["fabricated_numbers_blocked"] is True
    assert filtered["audit"]["post_filter_hallucination_rate"] == 0.0
    assert "3.5" not in filtered["summary"] and "80%" not in filtered["summary"]


def test_explain_rules_with_deepseek_requires_consent_and_filters_mocked_reply(monkeypatch):
    check_res = {
        "skill_id": "renewal_variants",
        "rule_results": [{"rule_id": "R_PLAN_HEIGHT", "category": "regulatory_control", "status": "blocked", "reason_code": "THRESHOLD_EXCEEDED"}],
        "retrieved_clauses": [
            {"clause_id": "rag_1_aaa", "origin_type": "rag_kb", "source": "控规导则", "excerpt": "..."},
            {"clause_id": "mat_priv_1", "origin_type": "project_material", "source": "私有资料", "excerpt": "secret-private-text"},
        ],
    }
    with pytest.raises(ContractError):
        explain_rules_with_deepseek(check_res, opt_in=False, public_data=True)

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-dummy-sp2-rules-test-0001")
    with patch("http.client.HTTPSConnection") as https:
        resp = https.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "summary": "建议优先复核建筑高度控制要求与风貌协调区退让关系。",
                        "cited_rule_ids": ["R_PLAN_HEIGHT", "R_FAKE_RULE"],
                        "cited_clause_ids": ["rag_1_aaa", "mat_priv_1"],
                    })
                }
            }],
        }).encode("utf-8")
        out = explain_rules_with_deepseek(check_res, opt_in=True, public_data=True)
        # Private project_material text must NEVER be sent on the wire
        wire = https.return_value.request.call_args.args[2].decode("utf-8")
        assert "secret-private-text" not in wire
        assert "mat_priv_1" not in wire
        assert out["cited_rule_ids"] == ["R_PLAN_HEIGHT"]
        assert out["cited_clause_ids"] == ["rag_1_aaa"]
        assert out["audit"]["rejected_fabricated_refs"] == ["R_FAKE_RULE"]
        assert out["audit"]["post_filter_hallucination_rate"] == 0.0
