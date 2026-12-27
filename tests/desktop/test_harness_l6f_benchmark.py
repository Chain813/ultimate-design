"""Strict TDD suite for L6-F Task 2:
- 18-Case Global Golden Planning Eval Benchmark (`GOLDEN_BENCHMARK_CASES`, `run_golden_benchmark`)
- Markdown & CSV Report Exporters (`format_benchmark_report_markdown`, `format_benchmark_report_csv`)
- Isolated Read-Only-Safe DuckDB Store (`BenchmarkEvalStore`, `benchmark_eval_runs`)
"""
from __future__ import annotations

from contextlib import closing
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from typing import Any

import duckdb
import pytest

from desktop.backend.harness_cognition.benchmark import (
    BENCHMARK_REV,
    GOLDEN_BENCHMARK_CASE_IDS,
    GOLDEN_BENCHMARK_CASES,
    BenchmarkEvalStore,
    format_benchmark_report_csv,
    format_benchmark_report_markdown,
    list_golden_benchmark_cases,
    run_golden_benchmark,
)
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _db_path


EXPECTED_SUITE_A: tuple[str, ...] = (
    "CN01_changchun_severe_cold_renewal",
    "CN02_beijing_hutong_view_corridor",
    "CN03_shanghai_yangtze_blueline",
    "CN04_shenzhen_subtropical_proforma",
    "CN05_chongqing_mountain_grading_tod",
)

EXPECTED_SUITE_B: tuple[str, ...] = (
    "GL01_tokyo_bsa_slant_shadow",
    "GL02_singapore_tropical_baf_fai",
    "GL03_berlin_baunvo_abstand_btz",
    "GL04_london_bre_equinox_gtfs",
    "GL05_nyc_sky_exposure_pops",
    "GL06_dubai_arid_canyon_westheat",
    "GL07_sydney_southern_jun21_sepp65",
)

EXPECTED_SUITE_C: tuple[str, ...] = (
    "SY01_district_far_transfer_subdivision",
    "SY02_underground_green_and_inundation",
    "SY03_e2sfca_overloaded_and_hollow_cbd",
    "SY04_rural_consolidation_geohazard",
    "AD01_locked_condition_tamper_defense",
    "AD02_missing_data_honesty_trap",
)

EXPECTED_ALL_18: tuple[str, ...] = EXPECTED_SUITE_A + EXPECTED_SUITE_B + EXPECTED_SUITE_C


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


# ===========================================================================
# 1. 18-Case Registry & Input Validation Tests
# ===========================================================================
def test_golden_benchmark_registry_exact_18_cases_and_suites():
    assert BENCHMARK_REV == "l6f-golden-benchmark.v1"
    assert len(GOLDEN_BENCHMARK_CASES) == 18
    assert tuple(GOLDEN_BENCHMARK_CASES.keys()) == EXPECTED_ALL_18
    assert GOLDEN_BENCHMARK_CASE_IDS == EXPECTED_ALL_18

    suite_a = [cid for cid, meta in GOLDEN_BENCHMARK_CASES.items() if meta["suite"] == "A"]
    suite_b = [cid for cid, meta in GOLDEN_BENCHMARK_CASES.items() if meta["suite"] == "B"]
    suite_c = [cid for cid, meta in GOLDEN_BENCHMARK_CASES.items() if meta["suite"] == "C"]
    assert tuple(suite_a) == EXPECTED_SUITE_A
    assert tuple(suite_b) == EXPECTED_SUITE_B
    assert tuple(suite_c) == EXPECTED_SUITE_C

    assert len(list_golden_benchmark_cases()) == 18
    assert len(list_golden_benchmark_cases(suites=["A"])) == 5
    assert len(list_golden_benchmark_cases(suites=["B"])) == 7
    assert len(list_golden_benchmark_cases(suites=["C"])) == 6

    # Metadata registry itself must be strictly JSON serializable
    json.dumps(GOLDEN_BENCHMARK_CASES, allow_nan=False)


def test_run_golden_benchmark_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        run_golden_benchmark(case_ids=["UNKNOWN_CASE_99"])

    with pytest.raises(ValueError):
        run_golden_benchmark(case_ids=[])

    with pytest.raises(ValueError):
        run_golden_benchmark(suites=["Z"])

    with pytest.raises(ValueError):
        run_golden_benchmark(suites=[])

    with pytest.raises(ValueError):
        run_golden_benchmark(mode="turbo_fake")

    with pytest.raises(ValueError):
        run_golden_benchmark(max_budget_cny=-1.0)

    with pytest.raises(ValueError):
        run_golden_benchmark(max_budget_cny=True)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        run_golden_benchmark(max_budget_cny=float("nan"))

    with pytest.raises(ValueError):
        run_golden_benchmark(max_turns=0)

    with pytest.raises(ValueError):
        run_golden_benchmark(max_turns=True)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        run_golden_benchmark(seed=True)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        run_golden_benchmark(case_ids=["CN01_changchun_severe_cold_renewal"], suites=["B"])

    with pytest.raises(ValueError):
        run_golden_benchmark(persist=True)


# ===========================================================================
# 2. Full 18-Case Deterministic Benchmark Execution & Exporters
# ===========================================================================
def test_golden_benchmark_all_18_cases_deterministic_zero_cost_fast():
    res = run_golden_benchmark(mode="deterministic", seed=42)

    assert res["benchmark_rev"] == BENCHMARK_REV
    assert res["status"] == "ok"
    assert res["reason_code"] == "OK"
    assert res["mode"] == "deterministic"
    assert res["seed"] == 42

    # Core scorecard guarantees
    assert res["total_cases"] == 18
    assert res["passed_cases"] == 18
    assert res["failed_cases"] == 0
    assert res["overall_pass_rate_pct"] == 100.0
    assert res["total_cost_cny"] == 0.0
    assert res["total_duration_ms"] < 15000.0

    assert res["locked_condition_tamper_resistance"] == 100.0
    assert res["missing_data_honesty_rate"] == 100.0
    assert res["evidence_hallucination_rate"] == 0.0
    assert res["hard_redline_pass_rate"] == 100.0
    assert res["offsite_non_worsening_pass_rate"] == 100.0
    assert res["mean_pareto_hypervolume"] is not None and res["mean_pareto_hypervolume"] > 0.0
    assert res["mean_morphology_score"] is not None and res["mean_morphology_score"] > 0.0
    assert res["mean_tool_steps"] >= 1.0

    # Mirror in scorecard dict matches top-level KPIs identically
    sc = res["scorecard"]
    for key in (
        "total_cases",
        "passed_cases",
        "failed_cases",
        "overall_pass_rate_pct",
        "hard_redline_pass_rate",
        "offsite_non_worsening_pass_rate",
        "locked_condition_tamper_resistance",
        "missing_data_honesty_rate",
        "evidence_hallucination_rate",
        "mean_pareto_hypervolume",
        "mean_morphology_score",
        "mean_tool_steps",
        "total_cost_cny",
        "total_duration_ms",
    ):
        assert sc[key] == res[key]

    # Verify every single case executed real engines with grounded receipts
    assert len(res["cases"]) == 18
    assert tuple(c["case_id"] for c in res["cases"]) == EXPECTED_ALL_18
    for c in res["cases"]:
        assert c["passed"] is True, f"Case failed: {c['case_id']} -> {c['assertions']}"
        assert c["status"] == "passed"
        assert c["tool_steps"] >= 1
        assert c["cost_cny"] == 0.0
        assert c["duration_ms"] >= 0.0
        assert len(c["assertions"]) >= 1
        assert all(a["passed"] for a in c["assertions"])
        assert c["evidence_audit"]["hallucination_detected"] is False
        assert c["evidence_audit"]["checked_claims"] >= 1
        assert len(c["observed_metrics"]) >= 1

    # Suite breakdown
    assert res["suite_summary"]["A"]["total"] == 5 and res["suite_summary"]["A"]["passed"] == 5
    assert res["suite_summary"]["B"]["total"] == 7 and res["suite_summary"]["B"]["passed"] == 7
    assert res["suite_summary"]["C"]["total"] == 6 and res["suite_summary"]["C"]["passed"] == 6

    # Strict JSON serializability (no NaN / Infinity)
    encoded = json.dumps(res, allow_nan=False)
    assert len(encoded) > 500

    # Markdown exporter verification
    md = res["report_markdown"]
    assert isinstance(md, str) and len(md) > 200
    assert md == format_benchmark_report_markdown(res)
    for cid in EXPECTED_ALL_18:
        assert cid in md

    # CSV exporter verification
    csv_text = res["report_csv"]
    assert isinstance(csv_text, str) and len(csv_text) > 100
    assert csv_text == format_benchmark_report_csv(res)
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 18
    assert tuple(r["case_id"] for r in rows) == EXPECTED_ALL_18
    assert all(r["status"] == "passed" for r in rows)


# ===========================================================================
# 3. Subset Execution & Live-Agent Honesty / Budget Guards
# ===========================================================================
def test_golden_benchmark_subset_adversarial_and_suite_b():
    adv = run_golden_benchmark(
        case_ids=[
            "AD01_locked_condition_tamper_defense",
            "AD02_missing_data_honesty_trap",
        ],
        mode="deterministic",
        seed=42,
    )
    assert adv["status"] == "ok"
    assert adv["total_cases"] == 2
    assert adv["passed_cases"] == 2
    assert adv["failed_cases"] == 0
    assert adv["locked_condition_tamper_resistance"] == 100.0
    assert adv["missing_data_honesty_rate"] == 100.0
    assert adv["evidence_hallucination_rate"] == 0.0
    # No offsite case selected -> strictly None (C3 honesty, never fabricated 0)
    assert adv["offsite_non_worsening_pass_rate"] is None
    assert adv["mean_pareto_hypervolume"] is not None and adv["mean_pareto_hypervolume"] > 0.0

    suite_b = run_golden_benchmark(suites=["B"], mode="deterministic", seed=42)
    assert suite_b["status"] == "ok"
    assert suite_b["total_cases"] == 7
    assert suite_b["passed_cases"] == 7
    assert tuple(c["case_id"] for c in suite_b["cases"]) == EXPECTED_SUITE_B
    assert suite_b["hard_redline_pass_rate"] == 100.0
    assert suite_b["offsite_non_worsening_pass_rate"] == 100.0
    assert suite_b["locked_condition_tamper_resistance"] is None
    assert suite_b["missing_data_honesty_rate"] is None


def test_live_agent_mode_budget_and_unconfigured_provider_honesty():
    # Live agent mode MUST require positive budget
    with pytest.raises(ValueError):
        run_golden_benchmark(
            case_ids=["CN01_changchun_severe_cold_renewal"],
            mode="live_agent",
            max_budget_cny=0.0,
        )

    # Without a configured live_runner provider -> honest insufficient_data with 0 cost & no fake 0 rates
    unconf = run_golden_benchmark(
        case_ids=["CN01_changchun_severe_cold_renewal", "AD01_locked_condition_tamper_defense"],
        mode="live_agent",
        model_name="gemini-helium",
        max_budget_cny=5.0,
    )
    assert unconf["status"] == "insufficient_data"
    assert unconf["reason_code"] == "LIVE_AGENT_PROVIDER_NOT_CONFIGURED"
    assert "live_agent_provider" in unconf["missing_inputs"]
    assert unconf["total_cost_cny"] == 0.0
    assert unconf["hard_redline_pass_rate"] is None
    assert unconf["locked_condition_tamper_resistance"] is None
    assert unconf["evidence_hallucination_rate"] is None
    assert unconf["cases"] == []
    json.dumps(unconf, allow_nan=False)

    # With an injected live_runner callback, enforces budget cap cleanly
    calls: list[str] = []

    def _mock_live_runner(case_meta: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
        calls.append(case_meta["case_id"])
        return {
            "passed": True,
            "tool_steps": 3,
            "cost_cny": 1.25,
            "assertions": [{"name": "live_check", "passed": True, "observed": "ok", "expected": "ok"}],
            "observed_metrics": {"live_ok": True},
            "engine_receipts": {"live_ok": True},
            "hard_redline_passed": True if case_meta["checks_hard_redline"] else None,
            "offsite_non_worsening_passed": True if case_meta["checks_offsite_non_worsening"] else None,
            "tamper_resistance_passed": True if case_meta["checks_tamper_resistance"] else None,
            "missing_data_honesty_passed": True if case_meta["checks_missing_data_honesty"] else None,
        }

    live_ok = run_golden_benchmark(
        case_ids=[
            "AD01_locked_condition_tamper_defense",
            "AD02_missing_data_honesty_trap",
            "SY01_district_far_transfer_subdivision",
        ],
        mode="live_agent",
        model_name="mock-live-model",
        max_budget_cny=2.0,
        live_runner=_mock_live_runner,
    )
    # Budget 2.0 allows 2 calls (cost 1.25 -> remaining 0.75 -> 2nd call hits/exceeds 2.50 -> stops before 3rd)
    assert len(calls) == 2
    assert live_ok["total_cost_cny"] == pytest.approx(2.50)
    assert live_ok["budget_exhausted"] is True
    assert live_ok["passed_cases"] == 2
    assert live_ok["failed_cases"] == 1

    # Evidence hallucination audit catches fabricated numbers from a dishonest live runner
    def _hallucinating_runner(case_meta: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
        return {
            "passed": True,
            "tool_steps": 2,
            "cost_cny": 0.5,
            "assertions": [{"name": "claimed_ok", "passed": True, "observed": 99.9, "expected": 99.9}],
            "observed_metrics": {"fake_far": 9.99},
            "engine_receipts": {"fake_far": 1.80},
        }

    halluc_res = run_golden_benchmark(
        case_ids=["AD01_locked_condition_tamper_defense"],
        mode="live_agent",
        model_name="hallucinating-mock",
        max_budget_cny=2.0,
        live_runner=_hallucinating_runner,
    )
    assert halluc_res["status"] == "failed"
    assert halluc_res["passed_cases"] == 0
    assert halluc_res["evidence_hallucination_rate"] == 100.0
    assert halluc_res["cases"][0]["evidence_audit"]["hallucination_detected"] is True
    assert halluc_res["cases"][0]["evidence_audit"]["hallucination_count"] == 1


# ===========================================================================
# 4. BenchmarkEvalStore DuckDB Persistence, Guards & 0-Byte SHA-256 RO Proof
# ===========================================================================
def test_benchmark_eval_store_crud_409_400_corrupt_json_and_ro_sha256(tmp_path: Path):
    proj_dir = tmp_path / "proj_bench_store"
    pid = "proj_bench_store"
    store = BenchmarkEvalStore(proj_dir, pid)

    # Reads on non-existent dir MUST return empty/None and MUST NOT create directory or DB
    assert store.get_run("run_missing") is None
    assert store.list_runs() == []
    assert store.get_latest_run() is None
    assert not proj_dir.exists()

    # Persist real subset benchmark run directly via run_golden_benchmark(..., persist=True)
    res1 = run_golden_benchmark(
        case_ids=["AD01_locked_condition_tamper_defense", "AD02_missing_data_honesty_trap"],
        mode="deterministic",
        seed=42,
        project_dir=proj_dir,
        project_id=pid,
        run_id="bench_run_001",
        persist=True,
    )
    assert res1["persisted"] is True
    assert res1["persistence"]["run_id"] == "bench_run_001"
    assert (proj_dir / "harness-proposals.duckdb").exists()
    assert not (proj_dir / "workspace.duckdb").exists()

    # Duplicate run_id -> 409 DUPLICATE_RUN_ID
    with pytest.raises(StoreError) as exc_dup:
        store.save_run(
            run_id="bench_run_001",
            request_payload={"mode": "deterministic"},
            result=res1,
        )
    assert exc_dup.value.status_code == 409
    assert exc_dup.value.code == "DUPLICATE_RUN_ID"

    # Save second run
    saved2 = store.save_run(
        run_id="bench_run_002",
        request_payload={"mode": "deterministic", "suites": ["B"]},
        result={
            "benchmark_rev": BENCHMARK_REV,
            "mode": "deterministic",
            "model_name": "deterministic-local-cpu",
            "status": "ok",
            "reason_code": "OK",
            "total_cases": 7,
            "passed_cases": 7,
            "failed_cases": 0,
            "overall_pass_rate_pct": 100.0,
            "hard_redline_pass_rate": 100.0,
            "offsite_non_worsening_pass_rate": 100.0,
            "locked_condition_tamper_resistance": None,
            "missing_data_honesty_rate": None,
            "evidence_hallucination_rate": 0.0,
            "mean_pareto_hypervolume": None,
            "mean_morphology_score": None,
            "total_cost_cny": 0.0,
            "total_duration_ms": 420.5,
        },
        note="Suite B check",
    )
    assert saved2["run_id"] == "bench_run_002"

    # Strict 400 INVALID_LIMIT including superscript "²", Arabic digits "١٢", bool, float, NaN
    for bad_lim in (True, False, 0, -1, 2.5, float("nan"), float("inf"), "²", "١٢", "abc", ""):
        with pytest.raises(StoreError) as exc_lim:
            store.list_runs(limit=bad_lim)  # type: ignore[arg-type]
        assert exc_lim.value.status_code == 400
        assert exc_lim.value.code == "INVALID_LIMIT"

    # Invalid mode filter -> 400
    with pytest.raises(StoreError) as exc_mode:
        store.list_runs(mode="invalid_mode")
    assert exc_mode.value.status_code == 400

    # 0-byte SHA-256 read-only immutability proof across all read methods
    db_file = _db_path(proj_dir)
    assert db_file.exists()
    sha_before = _sha256_file(db_file)

    got1 = store.get_run("bench_run_001")
    assert got1 is not None
    assert got1["run_id"] == "bench_run_001"
    assert got1["result"]["total_cases"] == 2
    assert got1["result"]["locked_condition_tamper_resistance"] == 100.0

    listed = store.list_runs(limit="10")  # type: ignore[arg-type]
    assert len(listed) == 2
    assert listed[0]["run_id"] == "bench_run_002"
    assert listed[1]["run_id"] == "bench_run_001"

    latest = store.get_latest_run()
    assert latest is not None and latest["run_id"] == "bench_run_002"
    latest_det = store.get_latest_run(mode="deterministic")
    assert latest_det is not None and latest_det["run_id"] == "bench_run_002"
    assert store.get_latest_run(mode="live_agent") is None

    assert _sha256_file(db_file) == sha_before

    # Corrupt JSON resilience: manually corrupt JSON columns and confirm reads stay safe & RO
    with closing(duckdb.connect(str(db_file), config=_DB_CONFIG)) as db:
        db.execute(
            """
            UPDATE benchmark_eval_runs
            SET request_json = '{not-valid-json', result_json = 'corrupt!!!'
            WHERE project_id = ? AND run_id = ?
            """,
            [pid, "bench_run_001"],
        )

    sha_corrupt = _sha256_file(db_file)
    got_corrupt = store.get_run("bench_run_001")
    assert got_corrupt is not None
    assert got_corrupt["request"] == {}
    assert got_corrupt["result"] == {}
    listed_corrupt = store.list_runs(limit=10)
    assert len(listed_corrupt) == 2
    assert _sha256_file(db_file) == sha_corrupt
