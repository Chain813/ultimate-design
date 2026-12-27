"""TDD suite for Harness L6-B Task 2:
Property Ownership Fragmentation Registry & Full-Cycle Urban Renewal Financial Pro Forma.
"""
from __future__ import annotations

from hashlib import sha256
import math
from pathlib import Path

import pytest

from desktop.backend.harness_district.renewal_proforma import (
    ALLOWED_OWNERSHIP_CLASSES,
    ALLOWED_RENEWAL_MODES,
    ParcelOwnershipStore,
    RenewalProFormaStore,
    _solve_irr_pct,
    analyze_ownership_fragmentation,
    solve_renewal_proforma,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_sp1.store import StoreError


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _base_proforma_kwargs() -> dict:
    return {
        "site_area_m2": 20_000.0,
        "demolish_gfa_m2": 15_000.0,
        "retain_renovate_gfa_m2": 2_000.0,
        "new_build_gfa_m2": 50_000.0,
        "resettlement_return_gfa_m2": 10_000.0,
        "public_handover_gfa_m2": 3_000.0,
        "self_held_operating_gfa_m2": 5_000.0,
        "underground_gfa_m2": 12_000.0,
        "underground_cost_per_m2": 4_500.0,
        "relocation_cost_per_m2": 12_000.0,
        "renovation_cost_per_m2": 3_500.0,
        "new_build_cost_per_m2": 6_500.0,
        "transition_rent_per_m2_yr": 480.0,
        "transition_years": 3.0,
        "infra_share_cny": 15_000_000.0,
        "land_premium_cny": 40_000_000.0,
        "sale_price_per_m2": 36_000.0,
        "annual_rent_per_m2": 1_200.0,
        "occupancy_curve": [0.7, 0.85, 0.92],
        "opex_ratio_pct": 25.0,
        "cap_rate_pct": 6.0,
        "debt_ratio_pct": 50.0,
        "debt_interest_rate_pct": 4.8,
        "discount_rate_pct": 8.0,
        "horizon_years": 5,
        "phasing_weights": [0.4, 0.35, 0.25, 0.0, 0.0, 0.0],
        "absorption_weights": [0.0, 0.0, 0.3, 0.4, 0.3, 0.0],
    }


def test_missing_price_returns_insufficient_data():
    kwargs = _base_proforma_kwargs()
    kwargs["sale_price_per_m2"] = None
    res = solve_renewal_proforma(**kwargs)

    assert res["status"] == "insufficient_data"
    assert res["reason_code"] == "MISSING_PROFORMA_INPUTS"
    assert "sale_price_per_m2" in res["missing_inputs"]
    assert res["npv_cny"] is None
    assert res["irr_pct"] is None
    assert res["dynamic_payback_years"] is None
    assert res["break_even_far"] is None
    assert res["total_capex_cny"] is None
    assert res["total_revenue_cny"] is None

    # Omitting multiple required fields reports every missing key honestly
    res2 = solve_renewal_proforma(
        site_area_m2=10_000.0,
        demolish_gfa_m2=5_000.0,
        retain_renovate_gfa_m2=0.0,
        new_build_gfa_m2=20_000.0,
        relocation_cost_per_m2=None,
        renovation_cost_per_m2=2_000.0,
        new_build_cost_per_m2=5_000.0,
        sale_price_per_m2=25_000.0,
        annual_rent_per_m2=800.0,
        discount_rate_pct=None,
        horizon_years=4,
    )
    assert res2["status"] == "insufficient_data"
    assert res2["reason_code"] == "MISSING_PROFORMA_INPUTS"
    assert set(res2["missing_inputs"]) == {"relocation_cost_per_m2", "discount_rate_pct"}
    assert res2["npv_cny"] is None
    assert res2["break_even_far"] is None

    # Positive underground GFA with explicitly missing OR completely omitted unit cost -> insufficient_data
    kwargs3 = _base_proforma_kwargs()
    kwargs3["underground_cost_per_m2"] = None
    res3 = solve_renewal_proforma(**kwargs3)
    assert res3["status"] == "insufficient_data"
    assert res3["reason_code"] == "MISSING_PROFORMA_INPUTS"
    assert "underground_cost_per_m2" in res3["missing_inputs"]

    kwargs4 = _base_proforma_kwargs()
    del kwargs4["underground_cost_per_m2"]
    res4 = solve_renewal_proforma(**kwargs4)
    assert res4["status"] == "insufficient_data"
    assert res4["reason_code"] == "MISSING_PROFORMA_INPUTS"
    assert "underground_cost_per_m2" in res4["missing_inputs"]

    # Zero underground GFA with omitted underground_cost_per_m2 stays valid; explicit 0.0 also valid
    kwargs_zero_ug = _base_proforma_kwargs()
    kwargs_zero_ug["underground_gfa_m2"] = 0.0
    del kwargs_zero_ug["underground_cost_per_m2"]
    res_zero_ug = solve_renewal_proforma(**kwargs_zero_ug)
    assert res_zero_ug["status"] == "ok"

    kwargs_explicit_zero = _base_proforma_kwargs()
    kwargs_explicit_zero["underground_cost_per_m2"] = 0.0
    assert solve_renewal_proforma(**kwargs_explicit_zero)["status"] == "ok"

    # Exact schema key parity between insufficient_data and ok responses
    for key in (
        "total_sales_revenue_cny",
        "total_operating_noi_cny",
        "total_terminal_value_cny",
        "total_subsidy_cny",
    ):
        assert key in res
        assert res[key] is None
    assert set(res.keys()) == set(res_zero_ug.keys())


@pytest.mark.parametrize(
    "patch",
    [
        {"sale_price_per_m2": True},
        {"sale_price_per_m2": -100.0},
        {"sale_price_per_m2": float("nan")},
        {"relocation_cost_per_m2": float("inf")},
        {"site_area_m2": 0.0},
        {"horizon_years": 0},
        {"horizon_years": 51},
        {"horizon_years": True},
        {"horizon_years": 3.5},
        {"discount_rate_pct": -1.0},
        {"phasing_weights": [0.5, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0]},
        {"occupancy_curve": [0.8, 1.2]},
        {"cap_rate_pct": 0.0},
    ],
)
def test_invalid_proforma_inputs_raise_value_error(patch: dict):
    kwargs = _base_proforma_kwargs()
    kwargs.update(patch)
    with pytest.raises(ValueError):
        solve_renewal_proforma(**kwargs)


def test_proforma_npv_irr_payback_and_breakeven_far_accuracy():
    # Part 1: Closed-form 2-year analytical case where exact NPV, IRR, Payback are known by hand.
    # Year 0: CapEx = 100M (site=10,000, demolish=0, new_build=20,000 * 5,000 = 100M)
    # Year 1: Sales = 60M (30% of 200M)
    # Year 2: Sales = 140M (70% of 200M)
    # Discount rate r = 10%:
    #   DCF_0 = -100M
    #   DCF_1 = 60M / 1.1 = 54,545,454.54545455 -> CumDCF_1 = -45,454,545.45454545
    #   DCF_2 = 140M / 1.21 = 115,702,479.33884298 -> CumDCF_2 = +70,247,933.88429752
    #   Exact NPV = 70,247,933.88429752
    #   Exact IRR: -100 + 60/(1+r) + 140/(1+r)^2 = 0 => 100x^2 - 60x - 140 = 0 (x=1+r)
    #              x = (60 + sqrt(3600 + 56000)) / 200 = (60 + sqrt(59600)) / 200 = 1.5206555615733703
    #              IRR = 52.06555615733703%
    #   Exact Payback: 1 + 45,454,545.45454545 / 115,702,479.33884298 = 1 + (50/1.1)/(140/1.21)
    #                = 1 + 55/140 = 1.3928571428571428 years
    simple = solve_renewal_proforma(
        site_area_m2=10_000.0,
        demolish_gfa_m2=0.0,
        retain_renovate_gfa_m2=0.0,
        new_build_gfa_m2=20_000.0,
        relocation_cost_per_m2=0.0,
        renovation_cost_per_m2=0.0,
        new_build_cost_per_m2=5_000.0,
        sale_price_per_m2=10_000.0,
        annual_rent_per_m2=0.0,
        discount_rate_pct=10.0,
        horizon_years=2,
        phasing_weights=[1.0, 0.0, 0.0],
        absorption_weights=[0.0, 0.3, 0.7],
    )
    expected_npv = -100_000_000.0 + 60_000_000.0 / 1.1 + 140_000_000.0 / 1.21
    expected_irr = (((60.0 + math.sqrt(59_600.0)) / 200.0) - 1.0) * 100.0
    expected_payback = 1.0 + (55.0 / 140.0)

    assert simple["status"] == "ok"
    assert simple["reason_code"] == "OK"
    assert abs(simple["npv_cny"] - expected_npv) < 1.0
    assert abs(simple["irr_pct"] - expected_irr) < 0.05
    assert abs(simple["dynamic_payback_years"] - expected_payback) < 1e-5
    assert simple["peak_funding_gap_cny"] == pytest.approx(-100_000_000.0, abs=1.0)
    assert len(simple["cash_flow_table"]) == 3

    # Part 2: Full-cycle urban renewal case with relocation, resettlement return,
    # public handover, self-held NOI + terminal cap rate, underground garage, and debt.
    kwargs = _base_proforma_kwargs()
    res = solve_renewal_proforma(**kwargs)

    assert res["status"] == "ok"
    assert res["saleable_gfa_m2"] == pytest.approx(32_000.0)
    assert res["irr_pct"] is not None
    assert res["dynamic_payback_years"] is not None
    assert res["break_even_far"] is not None

    # Verify NPV against raw cash_flow_table entries
    r = kwargs["discount_rate_pct"] / 100.0
    table_npv = sum(row["net_cf_cny"] / ((1.0 + r) ** row["year"]) for row in res["cash_flow_table"])
    assert abs(res["npv_cny"] - table_npv) < 1.0

    # Verify IRR root satisfies NPV(irr) == 0 within ¥1.0
    r_irr = res["irr_pct"] / 100.0
    npv_at_irr = sum(row["net_cf_cny"] / ((1.0 + r_irr) ** row["year"]) for row in res["cash_flow_table"])
    assert abs(npv_at_irr) < 1.0

    # Verify break_even_far (total site FAR = (new_build + retain_renovate) / site_area)
    # roundtrip substitution yields abs(npv_cny) < 100.0
    be_kwargs = dict(kwargs)
    be_kwargs["new_build_gfa_m2"] = (
        res["break_even_far"] * kwargs["site_area_m2"] - kwargs["retain_renovate_gfa_m2"]
    )
    be_res = solve_renewal_proforma(**be_kwargs)
    assert abs(be_res["npv_cny"]) < 100.0


def test_unbalanced_renewal_blocks_and_flags_locked_far_gap(tmp_path: Path):
    pid = "proj_l6b_renewal_lock"
    ledger = PlanningConditionsLedgerStore(tmp_path, pid)
    ledger.lock_conditions(
        conditions={"max_far": 2.2, "max_height_m": 60.0},
        locked_by="human_ui",
        note="Statutory district regulatory plan cap",
    )

    # High relocation + resettlement burden makes FAR 2.0 deeply unprofitable,
    # requiring break_even_far > 2.2 (exceeding locked_max_far!).
    kwargs = {
        "site_area_m2": 15_000.0,
        "demolish_gfa_m2": 22_000.0,
        "retain_renovate_gfa_m2": 1_500.0,
        "new_build_gfa_m2": 30_000.0,  # FAR = 2.0
        "resettlement_return_gfa_m2": 14_000.0,
        "public_handover_gfa_m2": 3_000.0,
        "self_held_operating_gfa_m2": 2_000.0,
        "underground_gfa_m2": 10_000.0,
        "underground_cost_per_m2": 4_800.0,
        "relocation_cost_per_m2": 18_000.0,
        "renovation_cost_per_m2": 4_000.0,
        "new_build_cost_per_m2": 7_000.0,
        "transition_rent_per_m2_yr": 540.0,
        "transition_years": 3.0,
        "infra_share_cny": 20_000_000.0,
        "land_premium_cny": 30_000_000.0,
        "sale_price_per_m2": 32_000.0,
        "annual_rent_per_m2": 900.0,
        "opex_ratio_pct": 20.0,
        "cap_rate_pct": 6.5,
        "discount_rate_pct": 8.0,
        "horizon_years": 5,
        # Caller tries passing looser locked_max_far=4.0 -> L6-A lock MUST hard-clamp to 2.2!
        "locked_max_far": 4.0,
        "project_dir": tmp_path,
        "project_id": pid,
    }
    res = solve_renewal_proforma(**kwargs)

    assert res["status"] == "blocked"
    assert res["reason_code"] == "FINANCIAL_DEFICIT_UNBALANCED"
    assert res["npv_cny"] < 0.0
    assert res["locked_max_far"] == pytest.approx(2.2)
    assert res["planning_conditions_meta"]["locked_active"] is True
    assert "max_far" in res["planning_conditions_meta"]["clamped_fields"]
    assert res["break_even_far"] is not None
    assert res["break_even_far"] > 2.2
    assert res["feasible_under_locked_far"] is False
    assert res["needed_subsidy_cny"] > 0.0
    assert res["needed_extra_far"] > 0.0
    assert res["needed_cost_reduction_pct"] > 0.0

    # Roundtrip break_even_far (total site FAR) still hits NPV ~ 0
    be_kwargs = dict(kwargs)
    be_kwargs["new_build_gfa_m2"] = (
        res["break_even_far"] * kwargs["site_area_m2"] - kwargs["retain_renovate_gfa_m2"]
    )
    be_check = solve_renewal_proforma(**be_kwargs)
    assert abs(be_check["npv_cny"]) < 100.0

    # Applying exact needed_subsidy_cny balances NPV to >= 0 and status="ok"
    sub_kwargs = dict(kwargs)
    sub_kwargs["government_subsidy_cny"] = res["needed_subsidy_cny"]
    sub_check = solve_renewal_proforma(**sub_kwargs)
    assert abs(sub_check["npv_cny"]) < 1.0
    assert sub_check["status"] == "ok"


def test_proforma_target_irr_and_non_positive_marginal_contribution():
    # Positive NPV at 8% (IRR ~ 10.6%), but fails min_target_irr_pct=15.0%
    base = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 0.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 10_000.0,
        "relocation_cost_per_m2": 0.0,
        "renovation_cost_per_m2": 0.0,
        "new_build_cost_per_m2": 10_000.0,
        "sale_price_per_m2": 11_000.0,
        "annual_rent_per_m2": 0.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 1,
        "phasing_weights": [1.0, 0.0],
        "absorption_weights": [0.0, 1.0],
    }
    ok_res = solve_renewal_proforma(**base)
    assert ok_res["status"] == "ok"
    assert ok_res["irr_pct"] == pytest.approx(10.0, abs=1e-4)

    blocked_irr = solve_renewal_proforma(**base, min_target_irr_pct=15.0)
    assert blocked_irr["status"] == "blocked"
    assert blocked_irr["reason_code"] == "FINANCIAL_DEFICIT_UNBALANCED"
    assert blocked_irr["needed_subsidy_cny"] > 0.0
    sub_irr_ok = solve_renewal_proforma(
        **base,
        min_target_irr_pct=15.0,
        government_subsidy_cny=blocked_irr["needed_subsidy_cny"],
    )
    assert sub_irr_ok["status"] == "ok"
    assert sub_irr_ok["irr_pct"] >= 15.0 - 1e-6

    # Marginal net contribution <= 0 (sale price below build cost) -> break_even_far is None
    underwater = dict(base)
    underwater["sale_price_per_m2"] = 5_000.0
    uw_res = solve_renewal_proforma(**underwater)
    assert uw_res["status"] == "blocked"
    assert uw_res["break_even_far"] is None
    assert uw_res["needed_extra_far"] is None
    assert uw_res["dynamic_payback_years"] is None

    # All-negative cash flows -> irr_pct is None
    zero_rev = dict(base)
    zero_rev["sale_price_per_m2"] = 0.0
    zr_res = solve_renewal_proforma(**zero_rev)
    assert zr_res["irr_pct"] is None
    assert zr_res["dynamic_payback_years"] is None


def test_breakeven_far_includes_retained_renovation_and_pure_rental_feasibility():
    # Part 1: retain_renovate_gfa_m2 > 0 pushes total break_even_far > locked_max_far (2.2),
    # while new-build-only break-even FAR is < 2.2.
    # site=10,000, retain=6,000 (FAR 0.6), locked_max_far=2.2.
    # Build cost 10k at t=0, sale price 22k at t=1 (r=10% => s_pv=20k, c_pv=10k, m_pv=10k).
    # Fixed CapEx = demolish 10k * 16k + retain 6k * 3k = 178M => g_star = 17,800 m2 (new FAR 1.78 < 2.2),
    # total break-even FAR = (17,800 + 6,000) / 10,000 = 2.38 > 2.2!
    kwargs = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 10_000.0,
        "retain_renovate_gfa_m2": 6_000.0,
        "new_build_gfa_m2": 15_000.0,
        "relocation_cost_per_m2": 16_000.0,
        "renovation_cost_per_m2": 3_000.0,
        "new_build_cost_per_m2": 10_000.0,
        "sale_price_per_m2": 22_000.0,
        "annual_rent_per_m2": 0.0,
        "discount_rate_pct": 10.0,
        "horizon_years": 1,
        "phasing_weights": [1.0, 0.0],
        "absorption_weights": [0.0, 1.0],
        "locked_max_far": 2.2,
    }
    res = solve_renewal_proforma(**kwargs)
    assert res["status"] == "blocked"
    assert res["break_even_far"] == pytest.approx(2.38, abs=1e-6)
    assert res["feasible_under_locked_far"] is False

    # Roundtrip substituting break_even_far * site_area - retain_renovate_gfa_m2 hits NPV ~ 0
    be_kwargs = dict(kwargs)
    be_kwargs["new_build_gfa_m2"] = (
        res["break_even_far"] * kwargs["site_area_m2"] - kwargs["retain_renovate_gfa_m2"]
    )
    be_res = solve_renewal_proforma(**be_kwargs)
    assert abs(be_res["npv_cny"]) < 100.0

    # Part 2: Pure self-held rental renewal with positive NOI NPV and marginal_pv_per_m2 <= 0
    # (sale_price=0) should check total_site_far <= locked_max_far instead of blindly returning False.
    rental_base = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 0.0,
        "retain_renovate_gfa_m2": 5_000.0,
        "new_build_gfa_m2": 10_000.0,  # total_site_far = 1.5
        "self_held_operating_gfa_m2": 10_000.0,
        "relocation_cost_per_m2": 0.0,
        "renovation_cost_per_m2": 1_000.0,
        "new_build_cost_per_m2": 5_000.0,
        "sale_price_per_m2": 0.0,
        "annual_rent_per_m2": 1_500.0,
        "opex_ratio_pct": 10.0,
        "cap_rate_pct": 6.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 3,
        "phasing_weights": [1.0, 0.0, 0.0, 0.0],
        "absorption_weights": [0.0, 0.0, 0.0, 1.0],
    }
    ok_under_cap = solve_renewal_proforma(**rental_base, locked_max_far=2.0)
    assert ok_under_cap["status"] == "ok"
    assert ok_under_cap["npv_cny"] > 0.0
    assert ok_under_cap["break_even_far"] is None
    assert ok_under_cap["needed_extra_far"] == 0.0
    assert ok_under_cap["feasible_under_locked_far"] is True

    over_cap = solve_renewal_proforma(**rental_base, locked_max_far=1.2)
    assert over_cap["status"] == "ok"
    assert over_cap["break_even_far"] is None
    assert over_cap["feasible_under_locked_far"] is False


def test_needed_extra_far_accounts_for_target_irr_shortfall():
    # Positive NPV at 8% (IRR = 9.09%), blocked at min_target_irr_pct=15.0%
    # At r=15%: m_pv = 12,000/1.15 - 10,000 = +434.7826 > 0 => g_req = 23,000 => needed_extra_far = 1.3
    kwargs = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 1_000.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 10_000.0,
        "relocation_cost_per_m2": 10_000.0,
        "renovation_cost_per_m2": 0.0,
        "new_build_cost_per_m2": 10_000.0,
        "sale_price_per_m2": 12_000.0,
        "annual_rent_per_m2": 0.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 1,
        "phasing_weights": [1.0, 0.0],
        "absorption_weights": [0.0, 1.0],
        "min_target_irr_pct": 15.0,
    }
    res = solve_renewal_proforma(**kwargs)
    assert res["status"] == "blocked"
    assert res["reason_code"] == "FINANCIAL_DEFICIT_UNBALANCED"
    assert res["npv_cny"] > 0.0
    assert res["needed_extra_far"] is not None
    assert res["needed_extra_far"] == pytest.approx(1.3, abs=1e-5)

    # Roundtrip: adding needed_extra_far * site_area_m2 achieves irr_pct >= min_target_irr_pct
    rt_kwargs = dict(kwargs)
    rt_kwargs["new_build_gfa_m2"] = kwargs["new_build_gfa_m2"] + res["needed_extra_far"] * kwargs["site_area_m2"]
    rt_res = solve_renewal_proforma(**rt_kwargs)
    assert rt_res["status"] == "ok"
    assert rt_res["irr_pct"] is not None
    assert rt_res["irr_pct"] >= 15.0 - 1e-6

    # At min_target_irr_pct=25.0%: m_pv = 12,000/1.25 - 10,000 = -400 <= 0 => needed_extra_far is None
    impossible = dict(kwargs)
    impossible["min_target_irr_pct"] = 25.0
    imp_res = solve_renewal_proforma(**impossible)
    assert imp_res["status"] == "blocked"
    assert imp_res["needed_extra_far"] is None


def test_ownership_fragmentation_and_consent_threshold():
    assert ALLOWED_OWNERSHIP_CLASSES == frozenset({
        "state_owned_allocated",
        "state_owned_granted",
        "collective_construction",
        "private_residential_strata",
        "public_institution",
        "mixed_unknown",
    })

    # Empty records -> insufficient_data
    empty = analyze_ownership_fragmentation([])
    assert empty["status"] == "insufficient_data"
    assert empty["reason_code"] == "MISSING_OWNERSHIP_REGISTRY"
    assert empty["missing_inputs"] == ["ownership_records"]
    assert empty["fragmentation_index"] is None
    assert empty["weighted_consent_rate_pct"] is None

    # Missing consent rate -> honestly insufficient_data (never substitutes 0)
    missing_consent = analyze_ownership_fragmentation([
        {
            "parcel_id": "P-01",
            "ownership_class": "private_residential_strata",
            "area_m2": 6_000.0,
            "household_count": 120,
            "consent_rate_pct": None,
        },
        {
            "parcel_id": "P-02",
            "ownership_class": "collective_construction",
            "area_m2": 4_000.0,
            "household_count": 30,
            "consent_rate_pct": 85.0,
        },
    ])
    assert missing_consent["status"] == "insufficient_data"
    assert missing_consent["reason_code"] == "MISSING_CONSENT_DATA"
    assert "consent_rate_pct" in missing_consent["missing_inputs"]
    assert missing_consent["weighted_consent_rate_pct"] is None
    assert missing_consent["fragmentation_index"] is not None

    # Mixed strata + collective with consent < 80% -> blocked CRITICAL_HOLDOUT_RISK
    records_low = [
        {
            "parcel_id": "P-01",
            "ownership_class": "private_residential_strata",
            "area_m2": 6_000.0,
            "household_count": 180,
            "consent_rate_pct": 68.0,
        },
        {
            "parcel_id": "P-02",
            "ownership_class": "collective_construction",
            "area_m2": 4_000.0,
            "household_count": 40,
            "consent_rate_pct": 82.0,
        },
        {
            "parcel_id": "P-03",
            "ownership_class": "state_owned_allocated",
            "area_m2": 2_000.0,
            "household_count": 0,
            "consent_rate_pct": 95.0,
        },
    ]
    # Area-weighted consent = (6000*68 + 4000*82 + 2000*95) / 12000 = 926000 / 12000 = 77.1667% < 80%
    res_low = analyze_ownership_fragmentation(records_low, renewal_mode="organic_mixed")
    assert res_low["status"] == "blocked"
    assert res_low["reason_code"] == "CRITICAL_HOLDOUT_RISK"
    assert res_low["relocation_risk_tier"] == "critical_holdout_risk"
    assert res_low["weighted_consent_rate_pct"] == pytest.approx(77.17, abs=0.05)
    assert res_low["consent_threshold_pct"] == pytest.approx(80.0)
    assert 0.0 < res_low["normalized_entropy"] <= 1.0
    assert 0.0 < res_low["fragmentation_index"] <= 1.0
    assert res_low["households_per_ha"] == pytest.approx(220.0 / 1.2, abs=0.05)
    assert "P-01" in res_low["holdout_parcels"]

    # Same parcels with 90% consent -> ok for organic_mixed (80%), blocked for full_demolition (95%)
    records_mid = [dict(r, consent_rate_pct=90.0) for r in records_low]
    res_organic = analyze_ownership_fragmentation(records_mid, renewal_mode="organic_mixed")
    assert res_organic["status"] == "ok"
    assert res_organic["relocation_risk_tier"] in {"low", "medium", "high"}

    res_demo = analyze_ownership_fragmentation(records_mid, renewal_mode="full_demolition")
    assert res_demo["status"] == "blocked"
    assert res_demo["reason_code"] == "CRITICAL_HOLDOUT_RISK"
    assert res_demo["consent_threshold_pct"] == pytest.approx(95.0)

    # Explicit consent_threshold_pct override + single-class zero entropy (not -0.0)
    res_override = analyze_ownership_fragmentation(records_mid, consent_threshold_pct=92.0)
    assert res_override["status"] == "blocked"
    assert res_override["reason_code"] == "CRITICAL_HOLDOUT_RISK"
    assert res_override["consent_threshold_pct"] == pytest.approx(92.0)

    single_state = analyze_ownership_fragmentation([
        {
            "parcel_id": "P-STATE",
            "ownership_class": "state_owned_allocated",
            "area_m2": 10_000.0,
            "household_count": 0,
            "consent_rate_pct": 100.0,
        }
    ])
    assert single_state["status"] == "ok"
    assert single_state["shannon_entropy"] == 0.0
    assert not math.copysign(1.0, single_state["shannon_entropy"]) < 0.0
    assert single_state["normalized_entropy"] == 0.0
    assert single_state["fragmentation_index"] == 0.0
    assert single_state["relocation_risk_tier"] == "low"
    assert single_state["household_weighted_consent_rate_pct"] is None


def test_ownership_and_proforma_stores_readonly_immutability_and_transactions(tmp_path: Path):
    pid = "proj_l6b_store_ro"
    db_path = tmp_path / "harness-proposals.duckdb"
    own_store = ParcelOwnershipStore(tmp_path, pid)
    pf_store = RenewalProFormaStore(tmp_path, pid)

    # 1. Reads on absent DB must NOT create harness-proposals.duckdb
    assert own_store.list_records() == []
    assert own_store.get_record("P-01") is None
    assert pf_store.list_models() == []
    assert pf_store.get_model("pf_missing") is None
    assert not db_path.exists()

    # 2. Create harness-proposals.duckdb with ONLY an unrelated L6-A table;
    #    reads on missing L6-B tables must leave DB 0-byte SHA-256 identical!
    PlanningConditionsLedgerStore(tmp_path, pid).save_draft(conditions={"max_far": 2.5})
    assert db_path.exists()
    before_sha = _file_sha256(db_path)

    assert own_store.list_records() == []
    assert own_store.get_record("P-01") is None
    assert pf_store.list_models() == []
    assert pf_store.get_model("pf_missing") is None
    assert _file_sha256(db_path) == before_sha

    # 3. Transactional validation: invalid record rejects whole batch
    with pytest.raises(StoreError):
        own_store.upsert_records(
            [
                {
                    "parcel_id": "P-01",
                    "ownership_class": "private_residential_strata",
                    "area_m2": 5_000.0,
                    "household_count": 80,
                    "consent_rate_pct": 85.0,
                },
                {
                    "parcel_id": "P-02",
                    "ownership_class": "bogus_class",
                    "area_m2": 3_000.0,
                    "household_count": 10,
                    "consent_rate_pct": 90.0,
                },
            ],
            verified_by="human_ui",
        )
    assert own_store.list_records() == []

    # Empty/non-human_ui verified_by, out-of-range consent_rate_pct, invalid area_m2 / household_count rejected
    for bad_records, bad_actor in [
        (
            [{
                "parcel_id": "P-01",
                "ownership_class": "state_owned_granted",
                "area_m2": 4_000.0,
                "household_count": 0,
                "consent_rate_pct": 100.0,
            }],
            "   ",
        ),
        (
            [{
                "parcel_id": "P-01",
                "ownership_class": "state_owned_granted",
                "area_m2": 4_000.0,
                "household_count": 0,
                "consent_rate_pct": 105.0,
            }],
            "human_ui",
        ),
        (
            [{
                "parcel_id": "P-01",
                "ownership_class": "state_owned_granted",
                "area_m2": 0.0,
                "household_count": 0,
                "consent_rate_pct": 90.0,
            }],
            "human_ui",
        ),
        (
            [{
                "parcel_id": "P-01",
                "ownership_class": "state_owned_granted",
                "area_m2": 4_000.0,
                "household_count": -1,
                "consent_rate_pct": 90.0,
            }],
            "human_ui",
        ),
    ]:
        with pytest.raises(StoreError):
            own_store.upsert_records(bad_records, verified_by=bad_actor)

    # C7 Ownership Sovereignty: exact "human_ui" required (top-level AND per-item) -> 403
    valid_own_item = {
        "parcel_id": "P-SOV",
        "ownership_class": "state_owned_granted",
        "area_m2": 4_000.0,
        "household_count": 0,
        "consent_rate_pct": 100.0,
    }
    for bad_actor in ("agent", "ai", " human_ui ", "HUMAN_UI", "surveyor_wang", "", None):
        with pytest.raises(StoreError) as exc_top:
            own_store.upsert_records([valid_own_item], verified_by=bad_actor)  # type: ignore[arg-type]
        assert exc_top.value.code == "HUMAN_ONLY_OWNERSHIP_SOVEREIGNTY"
        assert exc_top.value.status_code == 403

        if bad_actor is not None:
            with pytest.raises(StoreError) as exc_item:
                own_store.upsert_records([{**valid_own_item, "verified_by": bad_actor}], verified_by="human_ui")
            assert exc_item.value.code == "HUMAN_ONLY_OWNERSHIP_SOVEREIGNTY"
            assert exc_item.value.status_code == 403

    # 4. Valid upsert + update-on-conflict + read-only SHA-256 immutability after write
    saved = own_store.upsert_records(
        [
            {
                "parcel_id": "P-01",
                "ownership_class": "private_residential_strata",
                "area_m2": 5_000.0,
                "household_count": 80,
                "consent_rate_pct": 72.0,
                "note": "Phase 1 survey",
            },
            {
                "parcel_id": "P-02",
                "ownership_class": "collective_construction",
                "area_m2": 3_000.0,
                "household_count": 20,
                "consent_rate_pct": None,
            },
        ],
        verified_by="human_ui",
    )
    assert len(saved) == 2
    assert own_store.get_record("P-01")["consent_rate_pct"] == pytest.approx(72.0)
    assert own_store.get_record("P-02")["consent_rate_pct"] is None

    # Update P-02 consent rate
    own_store.upsert_records(
        [
            {
                "parcel_id": "P-02",
                "ownership_class": "collective_construction",
                "area_m2": 3_000.0,
                "household_count": 20,
                "consent_rate_pct": 88.0,
            }
        ],
        verified_by="human_ui",
    )
    rec2 = own_store.get_record("P-02")
    assert rec2["consent_rate_pct"] == pytest.approx(88.0)
    assert rec2["verified_by"] == "human_ui"

    # 5. Save & reload RenewalProFormaStore model + verify read-only SHA-256 invariance
    inputs = _base_proforma_kwargs()
    result = solve_renewal_proforma(**inputs)
    saved_model = pf_store.save_model(
        title="Baseline Renewal Pro Forma",
        inputs=inputs,
        result=result,
        created_by="planner_chen",
        note="Initial balanced test",
    )
    assert saved_model["model_id"].startswith("pf_")
    assert saved_model["status"] == "ok"

    sha_after_writes = _file_sha256(db_path)
    listed = pf_store.list_models()
    assert len(listed) == 1
    assert listed[0]["model_id"] == saved_model["model_id"]
    fetched = pf_store.get_model(saved_model["model_id"])
    assert fetched is not None
    assert fetched["result"]["npv_cny"] == pytest.approx(result["npv_cny"])
    assert own_store.list_records()[0]["parcel_id"] == "P-01"
    assert _file_sha256(db_path) == sha_after_writes


def test_irr_ok_high_irr_over_200_and_all_positive_inflows_and_multi_sign_subsidy():
    # 1. IRR = +300% (> +200% upper search bound, so irr_pct is None) MUST pass min_target_irr_pct=15%
    high_irr = solve_renewal_proforma(
        site_area_m2=10_000.0,
        demolish_gfa_m2=0.0,
        retain_renovate_gfa_m2=0.0,
        new_build_gfa_m2=10_000.0,
        relocation_cost_per_m2=0.0,
        renovation_cost_per_m2=0.0,
        new_build_cost_per_m2=10_000.0,
        sale_price_per_m2=40_000.0,
        annual_rent_per_m2=0.0,
        discount_rate_pct=8.0,
        horizon_years=1,
        phasing_weights=[1.0, 0.0],
        absorption_weights=[0.0, 1.0],
        min_target_irr_pct=15.0,
    )
    assert high_irr["irr_pct"] is None
    assert high_irr["npv_cny"] > 0.0
    assert high_irr["status"] == "ok"
    assert high_irr["reason_code"] == "OK"

    # 2. All-nonnegative stream with positive inflow (0 cost, positive sales) MUST pass min_target_irr_pct
    all_pos = solve_renewal_proforma(
        site_area_m2=10_000.0,
        demolish_gfa_m2=0.0,
        retain_renovate_gfa_m2=0.0,
        new_build_gfa_m2=10_000.0,
        relocation_cost_per_m2=0.0,
        renovation_cost_per_m2=0.0,
        new_build_cost_per_m2=0.0,
        sale_price_per_m2=10_000.0,
        annual_rent_per_m2=0.0,
        discount_rate_pct=8.0,
        horizon_years=1,
        phasing_weights=[1.0, 0.0],
        absorption_weights=[0.0, 1.0],
        min_target_irr_pct=15.0,
    )
    assert all_pos["irr_pct"] is None
    assert all_pos["status"] == "ok"

    # 3. All-zero, all-negative, and sub--50% IRR (-75%) remain blocked under min_target_irr_pct
    for build_c, sale_p, target in [
        (0.0, 0.0, 10.0),
        (10_000.0, 0.0, 10.0),
        (10_000.0, 2_500.0, -40.0),
    ]:
        blk = solve_renewal_proforma(
            site_area_m2=10_000.0,
            demolish_gfa_m2=0.0,
            retain_renovate_gfa_m2=0.0,
            new_build_gfa_m2=10_000.0,
            relocation_cost_per_m2=0.0,
            renovation_cost_per_m2=0.0,
            new_build_cost_per_m2=build_c,
            sale_price_per_m2=sale_p,
            annual_rent_per_m2=0.0,
            discount_rate_pct=8.0,
            horizon_years=1,
            phasing_weights=[1.0, 0.0],
            absorption_weights=[0.0, 1.0],
            min_target_irr_pct=target,
        )
        assert blk["status"] == "blocked"
        assert blk["reason_code"] == "FINANCIAL_DEFICIT_UNBALANCED"

    # 4. Multi-sign-change phased project with large t=0 needed_subsidy_cny roundtrip MUST return status="ok"
    phased_kwargs = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 15_000.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 20_000.0,
        "relocation_cost_per_m2": 20_000.0,
        "renovation_cost_per_m2": 0.0,
        "new_build_cost_per_m2": 10_000.0,
        "sale_price_per_m2": 12_000.0,
        "annual_rent_per_m2": 0.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 4,
        "phasing_weights": [0.4, 0.35, 0.25, 0.0, 0.0],
        "absorption_weights": [0.0, 0.0, 0.3, 0.4, 0.3],
        "min_target_irr_pct": 15.0,
    }
    phased_blk = solve_renewal_proforma(**phased_kwargs)
    assert phased_blk["status"] == "blocked"
    assert phased_blk["needed_subsidy_cny"] > 0.0
    phased_sub = solve_renewal_proforma(
        **phased_kwargs,
        government_subsidy_cny=phased_blk["needed_subsidy_cny"],
    )
    assert phased_sub["cash_flow_table"][0]["net_cf_cny"] > 0.0
    assert phased_sub["cash_flow_table"][1]["net_cf_cny"] < 0.0
    assert phased_sub["status"] == "ok"


def test_irr_scale_invariance_small_and_large_cashflows():
    # Small-scale cash flows must not trip absolute 1e-9 endpoint/zero tolerance
    assert _solve_irr_pct([-1e-9, 2e-9]) == pytest.approx(100.0, abs=1e-6)
    assert _solve_irr_pct([-1e-9, 1.5e-9]) == pytest.approx(50.0, abs=1e-6)

    # Large-scale long-horizon (50 yr) cash flows must not overflow float64 sign products
    long_cfs = [-1e15] + [0.0] * 49 + [2e15]
    expected_50yr = ((2.0 ** (1.0 / 50.0)) - 1.0) * 100.0
    assert _solve_irr_pct(long_cfs) == pytest.approx(expected_50yr, abs=1e-5)

    # Multi-sign-change cash flow with both +->- (50%) and -->+ (100%) prefers investment +->- root
    # NPV(r) = 100 - 350/(1+r) + 300/(1+r)^2 = 100*(1 - 1.5x)*(1 - 2x) => roots r=50% (+->-) and r=100% (-->+)
    assert _solve_irr_pct([100.0, -350.0, 300.0]) == pytest.approx(50.0, abs=1e-5)


def test_needed_cost_reduction_pct_ceil_roundtrip_and_zero_discount_rate():
    # Exact raw_pct = 2.344% at discount_rate_pct=0.0: ceil gives 2.35% (old round() gave 2.34% -> still blocked)
    kwargs = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 0.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 10_000.0,
        "relocation_cost_per_m2": 0.0,
        "renovation_cost_per_m2": 0.0,
        "new_build_cost_per_m2": 10_000.0,
        "sale_price_per_m2": 9_765.6,
        "annual_rent_per_m2": 0.0,
        "discount_rate_pct": 0.0,
        "horizon_years": 1,
        "phasing_weights": [1.0, 0.0],
        "absorption_weights": [0.0, 1.0],
    }
    res = solve_renewal_proforma(**kwargs)
    assert res["status"] == "blocked"
    assert res["npv_cny"] == pytest.approx(res["net_profit_cny"], abs=0.01)
    assert res["needed_cost_reduction_pct"] == pytest.approx(2.35, abs=1e-6)

    # Applying needed_cost_reduction_pct to CapEx deterministically balances NPV >= 0 & status="ok"
    cut = 1.0 - res["needed_cost_reduction_pct"] / 100.0
    cut_kwargs = dict(kwargs)
    cut_kwargs["new_build_cost_per_m2"] = kwargs["new_build_cost_per_m2"] * cut
    cut_res = solve_renewal_proforma(**cut_kwargs)
    assert cut_res["npv_cny"] >= 0.0
    assert cut_res["status"] == "ok"

    # Zero revenue -> needed_cost_reduction_pct clamped at 100.0 (never > 100.0)
    zero_rev = dict(kwargs)
    zero_rev["sale_price_per_m2"] = 0.0
    zr_res = solve_renewal_proforma(**zero_rev)
    assert zr_res["needed_cost_reduction_pct"] == pytest.approx(100.0)


def test_validation_edge_cases_weights_overflow_and_renewal_mode():
    # Invalid weights must raise ValueError BEFORE missing-input check even when horizon_years=None
    for bad_kw in [
        {"phasing_weights": [-0.1, 1.1]},
        {"phasing_weights": [0.0, 0.0]},
        {"phasing_weights": "invalid"},
        {"absorption_weights": [-1.0, 2.0]},
        {"absorption_weights": []},
    ]:
        with pytest.raises(ValueError):
            solve_renewal_proforma(horizon_years=None, sale_price_per_m2=None, **bad_kw)

    # Giant int causing float(val) OverflowError must raise ValueError cleanly
    kwargs = _base_proforma_kwargs()
    kwargs["sale_price_per_m2"] = 10**400
    with pytest.raises(ValueError):
        solve_renewal_proforma(**kwargs)

    # Explicit ALLOWED_RENEWAL_MODES rejects typos like "full_demolish"
    assert "full_demolition" in ALLOWED_RENEWAL_MODES
    assert "organic_mixed" in ALLOWED_RENEWAL_MODES
    with pytest.raises(ValueError):
        analyze_ownership_fragmentation([], renewal_mode="full_demolish")

    # Duplicate parcel_id and non-string parcel_id rejected in analyze_ownership_fragmentation
    with pytest.raises(ValueError, match="DUPLICATE_PARCEL_ID"):
        analyze_ownership_fragmentation([
            {
                "parcel_id": "P-01",
                "ownership_class": "state_owned_granted",
                "area_m2": 2_000.0,
                "household_count": 0,
                "consent_rate_pct": 100.0,
            },
            {
                "parcel_id": "P-01",
                "ownership_class": "collective_construction",
                "area_m2": 3_000.0,
                "household_count": 10,
                "consent_rate_pct": 90.0,
            },
        ])

    with pytest.raises(ValueError):
        analyze_ownership_fragmentation([
            {
                "parcel_id": 123,
                "ownership_class": "state_owned_granted",
                "area_m2": 2_000.0,
                "household_count": 0,
                "consent_rate_pct": 100.0,
            }
        ])


def test_stores_hardening_duplicates_malformed_json_limits_and_types(tmp_path: Path):
    import duckdb

    pid = "proj_l6b_hardening"
    own_store = ParcelOwnershipStore(tmp_path, pid)
    pf_store = RenewalProFormaStore(tmp_path, pid)

    # 1. ParcelOwnershipStore: duplicate parcel_id in batch, non-string parcel_id, overflow float & int64
    with pytest.raises(StoreError) as dup_exc:
        own_store.upsert_records(
            [
                {
                    "parcel_id": "P-01",
                    "ownership_class": "state_owned_granted",
                    "area_m2": 2_000.0,
                    "household_count": 0,
                    "consent_rate_pct": 100.0,
                },
                {
                    "parcel_id": "P-01",
                    "ownership_class": "collective_construction",
                    "area_m2": 3_000.0,
                    "household_count": 5,
                    "consent_rate_pct": 90.0,
                },
            ],
            verified_by="human_ui",
        )
    assert dup_exc.value.code == "DUPLICATE_PARCEL_ID"

    with pytest.raises(StoreError) as non_str_exc:
        own_store.upsert_records(
            [
                {
                    "parcel_id": 123,
                    "ownership_class": "state_owned_granted",
                    "area_m2": 2_000.0,
                    "household_count": 0,
                    "consent_rate_pct": 100.0,
                }
            ],
            verified_by="human_ui",
        )
    assert non_str_exc.value.code == "INVALID_PARCEL_ID"

    with pytest.raises(StoreError) as get_non_str:
        own_store.get_record(123)  # type: ignore[arg-type]
    assert get_non_str.value.code == "INVALID_PARCEL_ID"

    with pytest.raises(StoreError) as overflow_exc:
        own_store.upsert_records(
            [
                {
                    "parcel_id": "P-OVF",
                    "ownership_class": "state_owned_granted",
                    "area_m2": 10**400,
                    "household_count": 0,
                    "consent_rate_pct": 100.0,
                }
            ],
            verified_by="human_ui",
        )
    assert overflow_exc.value.code == "INVALID_AREA_M2"

    for field, code in [
        ("household_count", "INVALID_HOUSEHOLD_COUNT"),
        ("owner_count", "INVALID_OWNER_COUNT"),
    ]:
        rec = {
            "parcel_id": "P-BIG",
            "ownership_class": "state_owned_granted",
            "area_m2": 2_000.0,
            "household_count": 0,
            "consent_rate_pct": 100.0,
            field: 2**63,
        }
        with pytest.raises(StoreError) as int_exc:
            own_store.upsert_records([rec], verified_by="human_ui")
        assert int_exc.value.code == code

    # 2. RenewalProFormaStore: duplicate model_id -> 409, overwrite=True works, limit validation, corrupt JSON safe
    inputs = _base_proforma_kwargs()
    result = solve_renewal_proforma(**inputs)
    m1 = pf_store.save_model(
        title="Model One",
        inputs=inputs,
        result=result,
        created_by="planner_chen",
        model_id="pf_fixed_01",
    )
    assert m1["model_id"] == "pf_fixed_01"

    with pytest.raises(StoreError) as dup_model_exc:
        pf_store.save_model(
            title="Duplicate Attempt",
            inputs=inputs,
            result=result,
            created_by="planner_chen",
            model_id="pf_fixed_01",
        )
    assert dup_model_exc.value.code == "DUPLICATE_MODEL_ID"
    assert dup_model_exc.value.status_code == 409

    m1_updated = pf_store.save_model(
        title="Model One Updated",
        inputs=inputs,
        result=result,
        created_by="planner_chen",
        model_id="pf_fixed_01",
        overwrite=True,
    )
    assert m1_updated["title"] == "Model One Updated"

    pf_store.save_model(
        title="Model Two",
        inputs=inputs,
        result=result,
        created_by="planner_chen",
        model_id="pf_fixed_02",
    )
    assert len(pf_store.list_models(limit=1)) == 1
    assert len(pf_store.list_models(limit=10)) == 2
    assert len(pf_store.list_models(limit="10")) == 2  # type: ignore[arg-type]
    for bad_limit in [True, False, 0, -1, 201, 501, "abc", "²", "9" * 5000, 1.5, float("nan"), None]:
        with pytest.raises(StoreError) as lim_exc:
            pf_store.list_models(limit=bad_limit)  # type: ignore[arg-type]
        assert lim_exc.value.code == "INVALID_LIMIT"
        assert lim_exc.value.status_code == 400

    # Corrupt JSON directly in DuckDB and verify read methods degrade safely without raising JSONDecodeError
    db_path = tmp_path / "harness-proposals.duckdb"
    con = duckdb.connect(str(db_path))
    try:
        con.execute(
            """
            UPDATE renewal_proforma_models
            SET inputs_json = '{malformed', result_json = 'truncated'
            WHERE project_id = ? AND model_id = ?
            """,
            [pid, "pf_fixed_01"],
        )
    finally:
        con.close()

    corrupt_one = pf_store.get_model("pf_fixed_01")
    assert corrupt_one is not None
    assert corrupt_one["inputs"] == {}
    assert corrupt_one["result"] == {}
    all_models = pf_store.list_models()
    assert len(all_models) == 2

