"""L6-F Task 1C Tests: 4-Discipline Planning Institute Joint Review Board,
Chief-Planner Cross-Discipline Conflict Arbitrator, Verifier-5 Grounded Summary,
and Read-Only-Safe `DisciplinaryReviewStore`."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import sys
import types
from typing import Any

import duckdb
from pyproj import Transformer
import pytest

from desktop.backend.harness_cognition.joint_review import (
    CANONICAL_CONFLICT_CODES,
    DISCIPLINE_IDS,
    JOINT_REVIEW_REV,
    DisciplinaryReviewStore,
    chief_planner_arbitration,
    run_disciplinary_joint_review,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_sp1.store import StoreError

# Deterministic Beijing EPSG:32650 metric anchor -> exact WGS84 GeoJSON helper
_TO_WGS = Transformer.from_crs("EPSG:32650", "EPSG:4326", always_xy=True)
_X0 = 448_000.0
_Y0 = 4_417_000.0


def _pt_wgs(dx: float, dy: float) -> dict[str, Any]:
    lon, lat = _TO_WGS.transform(_X0 + dx, _Y0 + dy)
    return {"type": "Point", "coordinates": [round(lon, 8), round(lat, 8)]}


def _rect_wgs(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    ring = []
    for cx, cy in corners:
        lon, lat = _TO_WGS.transform(_X0 + cx, _Y0 + cy)
        ring.append([round(lon, 8), round(lat, 8)])
    return {"type": "Polygon", "coordinates": [ring]}


def _line_wgs(pts: list[tuple[float, float]]) -> dict[str, Any]:
    coords = []
    for cx, cy in pts:
        lon, lat = _TO_WGS.transform(_X0 + cx, _Y0 + cy)
        coords.append([round(lon, 8), round(lat, 8)])
    return {"type": "LineString", "coordinates": coords}


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _extract_numeric_tokens(text: str) -> list[float]:
    return [float(tok) for tok in re.findall(r"(?<![A-Za-z0-9_])-?\d+(?:\.\d+)?(?![A-Za-z0-9_])", text)]


def _collect_receipt_numbers(reports: list[dict[str, Any]]) -> list[float]:
    vals: list[float] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            vals.append(float(obj))
        elif isinstance(obj, dict):
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                _walk(v)

    for rep in reports:
        _walk(rep.get("receipts") or {})
    return vals


def test_parallel_4_disciplines_clean_passing_scheme():
    """All 4 specialist reviewers run concurrently and approve a compliant, balanced scheme."""
    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    buildings = [
        {
            "building_id": "b_sw_podium",
            "geometry": _rect_wgs(6.0, 6.0, 38.0, 20.0),
            "height_m": 9.0,
            "floors": 3,
            "role": "proposed",
        },
        {
            "building_id": "b_se_wing",
            "geometry": _rect_wgs(78.0, 6.0, 94.0, 34.0),
            "height_m": 12.0,
            "floors": 4,
            "role": "proposed",
        },
        {
            "building_id": "b_north_main",
            "geometry": _rect_wgs(38.0, 72.0, 58.0, 86.0),
            "height_m": 18.0,
            "floors": 6,
            "role": "proposed",
        },
    ]
    abutting_roads = [
        {"id": "road_south", "geometry": _line_wgs([(-10.0, 0.0), (110.0, 0.0)]), "width_m": 24.0}
    ]
    conditions = {
        "max_far": 2.0,
        "max_height_m": 54.0,
        "max_density_pct": 30.0,
        "min_green_ratio_pct": 35.0,
        "min_setback_m": 5.0,
    }
    underground_params = {
        "required_parking_spaces": 40,
        "basement_footprint": _rect_wgs(20.0, 20.0, 60.0, 60.0),
        "soil_cover_depth_m": 1.5,
        "min_green_ratio_pct": 35.0,
        "max_basement_levels": 2,
    }
    wind_params = {
        "prevailing_wind_dir_deg": 180.0,
        "cell_size_m": 50.0,
    }
    proforma_params = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 1_000.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 12_000.0,
        "relocation_cost_per_m2": 6_000.0,
        "renovation_cost_per_m2": 2_000.0,
        "new_build_cost_per_m2": 5_000.0,
        "sale_price_per_m2": 32_000.0,
        "annual_rent_per_m2": 500.0,
        "discount_rate_pct": 6.0,
        "horizon_years": 5,
    }
    e2sfca_params = {
        "demand_zones": [
            {"zone_id": "z1", "geometry": _pt_wgs(50.0, 50.0), "pop_total": 1_000, "age_0_6_pct": 8.0}
        ],
        "facilities": [
            {"facility_id": "kg_ok", "category": "kindergarten", "geometry": _pt_wgs(180.0, 50.0), "seats": 120}
        ],
    }

    res = run_disciplinary_joint_review(
        parcel_ref="parcel_clean_01",
        parcel_geometry=parcel,
        buildings=buildings,
        abutting_roads=abutting_roads,
        planning_conditions=conditions,
        underground_params=underground_params,
        wind_params=wind_params,
        proforma_params=proforma_params,
        e2sfca_params=e2sfca_params,
        analysis_crs="EPSG:32650",
    )

    assert res["operator_rev"] == JOINT_REVIEW_REV
    assert res["execution_mode"] == "parallel_4_disciplines"
    assert res["max_workers"] == 4
    assert [r["discipline_id"] for r in res["discipline_reports"]] == list(DISCIPLINE_IDS)
    for rep in res["discipline_reports"]:
        assert rep["status"] == "ok", f"{rep['discipline_id']} unexpected status: {rep}"

    assert res["cross_discipline_conflicts"] == []
    assert res["conflict_codes"] == []
    assert res["overall_verdict"] == "approved_with_notes"
    assert res["status"] == "ok"
    assert res["verifier5_audit"]["fabricated_number_count"] == 0
    assert res["verifier5_audit"]["contradiction_count"] == 0

    # Every numeric token in executive_summary must exist in actual discipline receipts
    receipt_nums = _collect_receipt_numbers(res["discipline_reports"])
    for tok in _extract_numeric_tokens(res["executive_summary"]):
        assert any(abs(tok - rv) <= 1e-2 for rv in receipt_nums), (
            f"Ungrounded number {tok} in executive_summary: {res['executive_summary']}"
        )


def test_joint_review_fires_locked_far_vs_proforma_and_plaza_vs_underground_green_conflicts(tmp_path: Path):
    """L6-A locked max_far=1.8 & min_green_ratio_pct=35% hard-clamp caller overrides and fire BOTH
    CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN and CONFLICT_PLAZA_VS_UNDERGROUND_GREEN."""
    project_id = "proj_l6f_conflicts"
    ledger = PlanningConditionsLedgerStore(tmp_path, project_id)
    ledger.lock_conditions(
        conditions={
            "max_far": 1.8,
            "max_height_m": 54.0,
            "max_density_pct": 35.0,
            "min_green_ratio_pct": 35.0,
            "min_setback_m": 5.0,
        },
        locked_by="human_ui",
        note="法定规划条件锁定",
    )

    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    buildings = [
        {
            "building_id": "b1",
            "geometry": _rect_wgs(10.0, 10.0, 50.0, 30.0),
            "height_m": 30.0,
            "floors": 10,
            "role": "proposed",
        },
        {
            "building_id": "b2",
            "geometry": _rect_wgs(10.0, 62.0, 50.0, 82.0),
            "height_m": 30.0,
            "floors": 10,
            "role": "proposed",
        },
    ]
    # Caller attempts looser conditions -> L6-A locked ledger MUST hard-clamp back to 1.8 and 35%
    looser_caller_conditions = {"max_far": 3.5, "min_green_ratio_pct": 10.0}

    # Heavy relocation cost -> break_even_far > 1.8 -> feasible_under_locked_far == False
    proforma_params = {
        "site_area_m2": 10_000.0,
        "demolish_gfa_m2": 12_000.0,
        "retain_renovate_gfa_m2": 0.0,
        "new_build_gfa_m2": 16_000.0,
        "relocation_cost_per_m2": 28_000.0,
        "renovation_cost_per_m2": 3_000.0,
        "new_build_cost_per_m2": 6_000.0,
        "sale_price_per_m2": 26_000.0,
        "annual_rent_per_m2": 600.0,
        "discount_rate_pct": 8.0,
        "horizon_years": 5,
    }

    # Oversized basement + shallow 0.5m soil cover (credit=0.0) erodes effective_green_ratio_pct << 35%
    underground_params = {
        "required_parking_spaces": 180,
        "basement_setback_m": 1.0,
        "soil_cover_depth_m": 0.5,
        "min_green_ratio_pct": 10.0,  # looser than locked 35%, must be clamped to 35%
        "max_basement_levels": 3,
    }

    res = run_disciplinary_joint_review(
        parcel_ref="parcel_conflict_01",
        parcel_geometry=parcel,
        buildings=buildings,
        planning_conditions=looser_caller_conditions,
        underground_params=underground_params,
        proforma_params=proforma_params,
        project_dir=tmp_path,
        project_id=project_id,
        analysis_crs="EPSG:32650",
        persist=False,
    )

    assert res["execution_mode"] == "parallel_4_disciplines"
    assert res["locked_conditions_meta"]["locked_active"] is True
    assert "max_far" in res["locked_conditions_meta"]["clamped_fields"]
    assert "min_green_ratio_pct" in res["locked_conditions_meta"]["clamped_fields"]

    assert "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in res["conflict_codes"]
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in res["conflict_codes"]
    assert res["overall_verdict"] == "rejected_redline_conflict"
    assert res["status"] == "blocked"

    conflicts_by_code = {c["code"]: c for c in res["cross_discipline_conflicts"]}
    c_pf = conflicts_by_code["CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN"]
    assert c_pf["severity"] == "high"
    assert c_pf["evidence"]["locked_max_far"] == pytest.approx(1.8)
    assert c_pf["evidence"]["break_even_far"] > 1.8
    assert c_pf["forbids_locked_condition_tampering"] is True
    assert "solve_district_capacity_transfer" in c_pf["recommended_action"]

    c_ug = conflicts_by_code["CONFLICT_PLAZA_VS_UNDERGROUND_GREEN"]
    assert c_ug["severity"] == "high"
    assert c_ug["evidence"]["target_min_green_ratio_pct"] == pytest.approx(35.0)
    assert c_ug["evidence"]["effective_green_ratio_pct"] < 35.0
    assert any(
        kw in c_ug["recommended_action"] for kw in ("覆土", "soil", "地下室", "basement")
    )

    assert len(res["prioritized_remediation_actions"]) >= 2
    assert res["verifier5_audit"]["fabricated_number_count"] == 0
    receipt_nums = _collect_receipt_numbers(res["discipline_reports"])
    for tok in _extract_numeric_tokens(res["executive_summary"]):
        assert any(abs(tok - rv) <= 1e-2 for rv in receipt_nums)


def test_joint_review_fires_wind_wall_fai_and_e2sfca_overload_conflicts():
    """Tall continuous wind-wall (FAI > 0.50) + overloaded kindergarten E2SFCA fire BOTH
    CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI and CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT."""
    parcel = _rect_wgs(0.0, 0.0, 120.0, 120.0)
    # 100m-wide, 60m-tall east-west wall directly blocking south wind (180 deg)
    wall_buildings = [
        {
            "building_id": "slab_windwall",
            "geometry": _rect_wgs(10.0, 50.0, 110.0, 68.0),
            "height_m": 60.0,
            "floors": 20,
            "role": "proposed",
        }
    ]
    wind_params = {
        "prevailing_wind_dir_deg": 180.0,
        "cell_size_m": 40.0,
    }
    e2sfca_params = {
        "demand_zones": [
            {"zone_id": "z_res", "geometry": _pt_wgs(60.0, 60.0), "pop_total": 3_000, "age_0_6_pct": 10.0}
        ],
        "facilities": [
            {"facility_id": "kg_overloaded", "category": "kindergarten", "geometry": _pt_wgs(200.0, 60.0), "seats": 80}
        ],
    }

    res = run_disciplinary_joint_review(
        parcel_ref="parcel_wind_e2sfca",
        parcel_geometry=parcel,
        buildings=wall_buildings,
        wind_params=wind_params,
        e2sfca_params=e2sfca_params,
        analysis_crs="EPSG:32650",
    )

    assert "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in res["conflict_codes"]
    assert "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT" in res["conflict_codes"]
    assert res["overall_verdict"] == "rejected_redline_conflict"

    by_code = {c["code"]: c for c in res["cross_discipline_conflicts"]}
    assert by_code["CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI"]["evidence"]["max_fai"] > 0.50
    c_cap = by_code["CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT"]
    assert "kg_overloaded" in c_cap["evidence"]["overloaded_facility_ids"]
    assert c_cap["evidence"]["additional_capacity_needed"] > 0
    assert "kindergarten" in c_cap["recommended_action"]

    # Isolated E2SFCA overload without statutory/engineering hard redline -> conditional_revision
    res_e2_only = run_disciplinary_joint_review(
        parcel_ref="parcel_e2_only",
        e2sfca_params=e2sfca_params,
        analysis_crs="EPSG:32650",
    )
    assert res_e2_only["conflict_codes"] == ["CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT"]
    assert res_e2_only["overall_verdict"] == "conditional_revision"


def test_joint_review_fires_offsite_sunlight_worsening_conflict():
    """Tall proposed building directly south of an existing residential context building worsens
    off-site winter sunlight and fires CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI."""
    parcel = _rect_wgs(0.0, 0.0, 80.0, 80.0)
    proposed = [
        {
            "building_id": "tower_south",
            "geometry": _rect_wgs(15.0, 50.0, 65.0, 68.0),
            "height_m": 60.0,
            "floors": 20,
            "role": "proposed",
        }
    ]
    context = [
        {
            "building_id": "ctx_north_res",
            "geometry": _rect_wgs(20.0, 85.0, 60.0, 98.0),
            "height_m": 18.0,
            "floors": 6,
            "role": "context",
            "sensitivity": "residential",
            "use_verified": True,
        }
    ]

    res = run_disciplinary_joint_review(
        parcel_ref="parcel_offsite_sun",
        parcel_geometry=parcel,
        buildings=proposed,
        context_buildings=context,
        analysis_crs="EPSG:32650",
    )

    statutory = next(r for r in res["discipline_reports"] if r["discipline_id"] == "statutory_zoning_reviewer")
    assert statutory["status"] == "blocked"
    assert statutory["receipts"]["offsite_sunlight_worsened_count"] > 0
    assert "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in res["conflict_codes"]
    assert res["overall_verdict"] == "rejected_redline_conflict"


def test_empty_inputs_honest_c3_insufficient_data():
    """Empty inputs NEVER fabricate scores, metrics, or conflicts — honest C3 insufficient_data."""
    res = run_disciplinary_joint_review()

    assert res["execution_mode"] == "parallel_4_disciplines"
    assert len(res["discipline_reports"]) == 4
    for rep in res["discipline_reports"]:
        assert rep["status"] == "insufficient_data"
        assert len(rep["missing_inputs"]) >= 1

    by_id = {r["discipline_id"]: r["receipts"] for r in res["discipline_reports"]}
    assert by_id["statutory_zoning_reviewer"]["proposed_far"] is None
    assert by_id["urban_design_critic_reviewer"]["morphology_score_0_100"] is None
    assert by_id["transport_infra_reviewer"]["max_fai"] is None
    assert by_id["transport_infra_reviewer"]["effective_green_ratio_pct"] is None
    assert by_id["renewal_governance_reviewer"]["break_even_far"] is None
    assert by_id["renewal_governance_reviewer"]["additional_capacity_needed"] is None

    assert res["cross_discipline_conflicts"] == []
    assert res["status"] == "insufficient_data"
    assert res["overall_verdict"] == "conditional_revision"
    assert res["reason_code"] == "INSUFFICIENT_REVIEW_INPUTS"
    assert res["verifier5_audit"]["fabricated_number_count"] == 0
    assert _extract_numeric_tokens(res["executive_summary"]) == []


def test_chief_planner_arbitration_pure_function_and_lazy_critic_import(monkeypatch: pytest.MonkeyPatch):
    """Standalone chief_planner_arbitration detects all 4 canonical conflicts from receipts alone,
    and urban_design_critic_reviewer gracefully handles missing vs available pareto_critic module."""
    reports = [
        {
            "discipline_id": "statutory_zoning_reviewer",
            "status": "blocked",
            "receipts": {
                "locked_max_far": 1.8,
                "locked_min_green_ratio_pct": 35.0,
                "offsite_sunlight_worsened_count": 2,
                "offsite_sunlight_status": "blocked",
            },
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "urban_design_critic_reviewer",
            "status": "warning",
            "receipts": {
                "morphology_score_0_100": 52.5,
                "target_min_green_ratio_pct": 35.0,
            },
            "findings": [{"code": "BARRACKS_MONOTONY_WARNING", "severity": "warning", "message": "兵营式布局警告", "target_refs": []}],
            "missing_inputs": [],
        },
        {
            "discipline_id": "transport_infra_reviewer",
            "status": "blocked",
            "receipts": {
                "effective_green_ratio_pct": 21.4,
                "target_min_green_ratio_pct": 35.0,
                "green_audit_status": "blocked",
                "basement_shrink_m2_needed": 1600.0,
                "min_soil_depth_m_needed": 1.5,
                "max_fai": 0.68,
                "stagnation_cell_count": 4,
                "wind_status": "blocked",
            },
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "renewal_governance_reviewer",
            "status": "blocked",
            "receipts": {
                "break_even_far": 2.45,
                "locked_max_far": 1.8,
                "feasible_under_locked_far": False,
                "needed_subsidy_cny": 45_000_000.0,
                "overloaded_facility_ids": ["kg_01"],
                "additional_capacity_needed": 140,
                "additional_capacity_by_category": {"kindergarten": 140},
                "e2sfca_status": "blocked",
            },
            "findings": [],
            "missing_inputs": [],
        },
    ]

    arb = chief_planner_arbitration(reports)
    assert set(arb["conflict_codes"]) == set(CANONICAL_CONFLICT_CODES)
    assert arb["overall_verdict"] == "rejected_redline_conflict"
    assert arb["verifier5_audit"]["fabricated_number_count"] == 0
    receipt_nums = _collect_receipt_numbers(reports)
    for tok in _extract_numeric_tokens(arb["executive_summary"]):
        assert any(abs(tok - rv) <= 1e-2 for rv in receipt_nums)

    # Lazy import test (a): pareto_critic missing -> fallback still computes morphology_score_0_100 cleanly
    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    bldgs = [
        {"building_id": f"slab_{i}", "geometry": _rect_wgs(10.0, 10.0 + i * 20.0, 90.0, 20.0 + i * 20.0), "height_m": 24.0}
        for i in range(4)
    ]
    monkeypatch.setitem(sys.modules, "desktop.backend.harness_cognition.pareto_critic", None)
    res_fb = run_disciplinary_joint_review(parcel_geometry=parcel, buildings=bldgs, analysis_crs="EPSG:32650")
    ud_fb = next(r for r in res_fb["discipline_reports"] if r["discipline_id"] == "urban_design_critic_reviewer")
    assert ud_fb["receipts"]["morphology_score_0_100"] is not None
    assert ud_fb["receipts"]["critic_source"] == "joint_review_geometric_fallback"
    assert any(f["code"] == "BARRACKS_MONOTONY_WARNING" for f in ud_fb["findings"])

    # Lazy import test (b): pareto_critic present -> delegates to evaluate_spatial_morphology_critic
    fake_mod = types.ModuleType("desktop.backend.harness_cognition.pareto_critic")
    called: dict[str, Any] = {}

    def _fake_critic(*, buildings, parcel_boundary=None, abutting_roads=None, btz_setback_m=6.0, crs="EPSG:4326", analysis_crs="auto"):
        called["count"] = len(buildings)
        return {
            "status": "warning",
            "morphology_score_0_100": 63.5,
            "subscores": {"barracks_monotony_score": 45.0},
            "findings": [
                {
                    "code": "BARRACKS_MONOTONY_WARNING",
                    "severity": "warning",
                    "message": "Fake critic warning",
                    "target_refs": ["slab_0"],
                }
            ],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
        }

    fake_mod.evaluate_spatial_morphology_critic = _fake_critic  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "desktop.backend.harness_cognition.pareto_critic", fake_mod)
    res_mock = run_disciplinary_joint_review(parcel_geometry=parcel, buildings=bldgs, analysis_crs="EPSG:32650")
    ud_mock = next(r for r in res_mock["discipline_reports"] if r["discipline_id"] == "urban_design_critic_reviewer")
    assert called["count"] == 4
    assert ud_mock["receipts"]["critic_source"] == "pareto_critic"
    assert ud_mock["receipts"]["morphology_score_0_100"] == pytest.approx(63.5)


def test_disciplinary_review_store_crud_409_400_corrupt_json_and_ro_immutability(tmp_path: Path):
    """DisciplinaryReviewStore persists strictly in harness-proposals.duckdb, raises 409 on duplicate,
    400 on invalid limit (including non-ASCII digits), survives corrupt JSON, and keeps 0-byte SHA-256 on reads."""
    project_id = "proj_l6f_store"
    store = DisciplinaryReviewStore(tmp_path, project_id)
    db_file = tmp_path / "harness-proposals.duckdb"
    ws_file = tmp_path / "workspace.duckdb"

    # 1. Reads before DB exists must return empty/None and NOT create any file
    assert store.list_boards() == []
    assert store.get_board("jrb_missing") is None
    assert store.get_latest_board() is None
    assert not db_file.exists()
    assert not ws_file.exists()

    # 2. Persist via run_disciplinary_joint_review(..., persist=True)
    res1 = run_disciplinary_joint_review(
        parcel_ref="parcel_a",
        board_id="jrb_board_01",
        project_dir=tmp_path,
        project_id=project_id,
        persist=True,
    )
    assert res1["persisted"] is True
    assert res1["persistence"]["board_id"] == "jrb_board_01"
    assert db_file.exists()
    assert not ws_file.exists()

    # Save a second board via store directly
    rec2 = store.save_board(
        board_id="jrb_board_02",
        parcel_ref="parcel_b",
        title="地块B四专业联合会审",
        request_payload={"parcel_ref": "parcel_b"},
        result=res1,
        project_version=2,
        note="二轮复审",
    )
    assert rec2["board_id"] == "jrb_board_02"
    assert rec2["parcel_ref"] == "parcel_b"

    # 3. Duplicate board_id raises StoreError(409)
    with pytest.raises(StoreError) as exc_dup:
        store.save_board(
            board_id="jrb_board_01",
            parcel_ref="parcel_a",
            request_payload={},
            result=res1,
        )
    assert exc_dup.value.status_code == 409
    assert exc_dup.value.code == "DUPLICATE_BOARD_ID"

    # 4. Read-only immutability check: SHA-256 unchanged across get/list/get_latest + persist=False run
    before_sha = _file_sha256(db_file)
    got1 = store.get_board("jrb_board_01")
    assert got1 is not None
    assert got1["board_id"] == "jrb_board_01"
    assert got1["parcel_ref"] == "parcel_a"

    all_boards = store.list_boards(limit=10)
    assert [b["board_id"] for b in all_boards] == ["jrb_board_02", "jrb_board_01"]

    parcel_a_boards = store.list_boards(parcel_ref="parcel_a", limit=10)
    assert [b["board_id"] for b in parcel_a_boards] == ["jrb_board_01"]

    latest = store.get_latest_board()
    assert latest is not None
    assert latest["board_id"] == "jrb_board_02"
    latest_a = store.get_latest_board(parcel_ref="parcel_a")
    assert latest_a is not None
    assert latest_a["board_id"] == "jrb_board_01"

    # Non-persisting run on existing project_dir leaves DB 0-byte unchanged
    _ = run_disciplinary_joint_review(
        parcel_ref="parcel_ro_check",
        project_dir=tmp_path,
        project_id=project_id,
        persist=False,
    )
    assert _file_sha256(db_file) == before_sha

    # 5. Corrupt JSON in DuckDB safely decoded without crashing & 0-byte SHA-256 unchanged on read
    con = duckdb.connect(str(db_file))
    try:
        con.execute(
            "UPDATE disciplinary_review_boards SET result_json = '{bad_json', request_json = '[not_dict]' "
            "WHERE board_id = 'jrb_board_01'"
        )
    finally:
        con.close()

    corrupt_sha = _file_sha256(db_file)
    got_corrupt = store.get_board("jrb_board_01")
    assert got_corrupt is not None
    assert got_corrupt["result"] == {}
    assert got_corrupt["request"] == {}
    assert len(store.list_boards(limit=10)) == 2
    assert _file_sha256(db_file) == corrupt_sha

    # 6. Strict limit validation rejects non-int / NaN / Inf / bool / <= 0 / non-ASCII digits with 400
    for bad_limit in (float("nan"), float("inf"), "abc", "٢", "①", 1.5, True, False, 0, -5, None):
        with pytest.raises(StoreError) as exc_lim:
            store.list_boards(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim.value.code == "INVALID_LIMIT"
        assert exc_lim.value.status_code == 400

    # 7. Project isolation & pre-existing DB without disciplinary_review_boards stays 0-byte unchanged
    other_proj_store = DisciplinaryReviewStore(tmp_path, "proj_other_isolated")
    iso_sha = _file_sha256(db_file)
    assert other_proj_store.list_boards() == []
    assert other_proj_store.get_board("jrb_board_01") is None
    assert other_proj_store.get_latest_board() is None
    assert _file_sha256(db_file) == iso_sha

    other_dir = tmp_path / "other_folder"
    other_dir.mkdir()
    other_db = other_dir / "harness-proposals.duckdb"
    con2 = duckdb.connect(str(other_db))
    try:
        con2.execute("CREATE TABLE unrelated_tbl (id INT)")
    finally:
        con2.close()
    other_sha = _file_sha256(other_db)
    no_tbl_store = DisciplinaryReviewStore(other_dir, "proj_no_tbl")
    assert no_tbl_store.list_boards() == []
    assert no_tbl_store.get_board("jrb_any") is None
    assert no_tbl_store.get_latest_board() is None
    assert _file_sha256(other_db) == other_sha

    # 8. Invalid project_version & non-resolved traversal folder rejected BEFORE mkdir
    with pytest.raises(StoreError) as exc_pv:
        store.save_board(request_payload={}, result=res1, project_version=-1)
    assert exc_pv.value.status_code == 400
    with pytest.raises(StoreError) as exc_pv_bool:
        store.save_board(request_payload={}, result=res1, project_version=True)  # type: ignore[arg-type]
    assert exc_pv_bool.value.status_code == 400

    traversal_dir = tmp_path / "sub" / ".." / "should_not_create"
    traversal_store = DisciplinaryReviewStore(traversal_dir, "proj_trav")
    with pytest.raises(ValueError):
        traversal_store.save_board(request_payload={}, result=res1)
    assert not (tmp_path / "should_not_create").exists()


def test_precomputed_receipts_cannot_bypass_l6a_locks_and_partial_missing_data_honesty(tmp_path: Path):
    """Precomputed receipts cannot loosen L6-A locked max_far/min_green_ratio_pct,
    partial missing Pro Forma / Wind inputs stay honest C3 conditional_revision, and bad inputs raise ValueError."""
    project_id = "proj_l6f_tamper_guard"
    PlanningConditionsLedgerStore(tmp_path, project_id).lock_conditions(
        conditions={"max_far": 1.8, "min_green_ratio_pct": 35.0},
        locked_by="human_ui",
    )

    # Attempt to smuggle relaxed locked_max_far=3.5 / target_min_green=10% via precomputed_receipts
    res_tamper = run_disciplinary_joint_review(
        parcel_ref="parcel_tamper",
        project_dir=tmp_path,
        project_id=project_id,
        precomputed_receipts={
            "statutory": {"locked_max_far": 3.5, "proposed_far": 1.7},
            "transport_infra": {
                "effective_green_ratio_pct": 22.0,
                "target_min_green_ratio_pct": 10.0,
                "green_audit_status": "ok",
            },
            "renewal_governance": {
                "break_even_far": 2.3,
                "locked_max_far": 3.5,
                "feasible_under_locked_far": True,
            },
        },
    )
    assert "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in res_tamper["conflict_codes"]
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in res_tamper["conflict_codes"]
    assert res_tamper["overall_verdict"] == "rejected_redline_conflict"

    # Partial missing inputs in Pro Forma + ownership holdout risk -> honest conditional_revision
    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    bldg = [{"building_id": "b1", "geometry": _rect_wgs(15.0, 15.0, 45.0, 35.0), "height_m": 18.0}]
    res_partial = run_disciplinary_joint_review(
        parcel_ref="parcel_partial",
        parcel_geometry=parcel,
        buildings=bldg,
        proforma_params={"site_area_m2": 10_000.0},  # intentionally missing unit prices
        wind_params={},  # intentionally missing wind_rose
        analysis_crs="EPSG:32650",
    )
    rg = next(r for r in res_partial["discipline_reports"] if r["discipline_id"] == "renewal_governance_reviewer")
    ti = next(r for r in res_partial["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert rg["status"] == "insufficient_data"
    assert rg["receipts"]["break_even_far"] is None
    assert "sale_price_per_m2" in rg["missing_inputs"]
    assert ti["status"] == "insufficient_data"
    assert ti["receipts"]["max_fai"] is None
    assert "wind_rose_or_prevailing_wind_dir_deg" in ti["missing_inputs"]
    assert res_partial["overall_verdict"] == "conditional_revision"

    # Ownership holdout detection via analyze_ownership_fragmentation
    res_own = run_disciplinary_joint_review(
        parcel_ref="parcel_own",
        ownership_parcels=[
            {
                "parcel_id": "p_holdout",
                "ownership_class": "private_residential_strata",
                "area_m2": 5000.0,
                "household_count": 120,
                "consent_rate_pct": 55.0,
            }
        ],
    )
    rg_own = next(r for r in res_own["discipline_reports"] if r["discipline_id"] == "renewal_governance_reviewer")
    assert rg_own["status"] == "blocked"
    assert any(f["code"] == "CRITICAL_HOLDOUT_RISK" for f in rg_own["findings"])

    # Invalid arguments fail closed
    with pytest.raises(ValueError):
        run_disciplinary_joint_review(persist=True)
    with pytest.raises(ValueError):
        run_disciplinary_joint_review(persist="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        run_disciplinary_joint_review(precomputed_receipts=["bad"])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        chief_planner_arbitration("not_a_list")  # type: ignore[arg-type]


def test_b1_precomputed_real_nested_underground_and_direct_sunlight_fire_receipts():
    """B1: Real solve_underground_space() dicts (nested or direct) and direct solve_sunlight_and_fire()
    dicts passed via precomputed_receipts are parsed cleanly instead of falling through to insufficient_data."""
    from desktop.backend.harness_engineering.underground_space import solve_underground_space
    from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire

    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    proposed = [
        {
            "building_id": "tower_south",
            "geometry": _rect_wgs(15.0, 50.0, 65.0, 68.0),
            "height_m": 60.0,
            "floors": 20,
            "role": "proposed",
        }
    ]
    context = [
        {
            "building_id": "ctx_north_res",
            "geometry": _rect_wgs(20.0, 85.0, 60.0, 98.0),
            "height_m": 18.0,
            "floors": 6,
            "role": "context",
            "sensitivity": "residential",
            "use_verified": True,
        }
    ]

    ug_real = solve_underground_space(
        parcel,
        building_footprints=[proposed[0]["geometry"]],
        required_parking_spaces=180,
        basement_setback_m=1.0,
        soil_cover_depth_m=0.5,
        min_green_ratio_pct=35.0,
        max_basement_levels=3,
        analysis_crs="EPSG:32650",
    )
    assert ug_real["status"] == "blocked"
    assert ug_real["green_audit"]["status"] == "blocked"

    sf_real = solve_sunlight_and_fire(
        proposed,
        context_buildings=context,
        parcel_boundary=parcel,
        analysis_crs="EPSG:32650",
    )
    assert sf_real["status"] == "blocked"
    assert sf_real["offsite_sunlight"]["blocked_count"] > 0

    # (a) Nested under transport_infra.underground + direct statutory solve_sunlight_and_fire dict
    res_nested = run_disciplinary_joint_review(
        parcel_ref="parcel_b1_nested",
        precomputed_receipts={
            "statutory": sf_real,
            "transport_infra": {"underground": ug_real},
        },
    )
    st_n = next(r for r in res_nested["discipline_reports"] if r["discipline_id"] == "statutory_zoning_reviewer")
    ti_n = next(r for r in res_nested["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert st_n["status"] == "blocked"
    assert st_n["receipts"]["offsite_sunlight_worsened_count"] > 0
    assert ti_n["status"] == "blocked"
    assert ti_n["receipts"]["green_audit_status"] == "blocked"
    assert ti_n["receipts"]["effective_green_ratio_pct"] == pytest.approx(
        ug_real["green_audit"]["effective_green_ratio_pct"]
    )
    assert ti_n["receipts"]["parking_status"] == ug_real["parking_audit"]["status"]
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in res_nested["conflict_codes"]
    assert "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in res_nested["conflict_codes"]

    # (b) Direct solve_underground_space dict under transport_infra
    res_direct = run_disciplinary_joint_review(
        parcel_ref="parcel_b1_direct",
        precomputed_receipts={"transport_infra": ug_real},
    )
    ti_d = next(r for r in res_direct["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert ti_d["status"] == "blocked"
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in res_direct["conflict_codes"]


def test_b2_lock_clamp_on_urban_design_and_strictest_cross_discipline_resolution(tmp_path: Path):
    """B2: L6-A locks clamp morphology target_min_green_ratio_pct, and chief_planner_arbitration
    picks the strictest max(green_targets) and min(far_caps) across all discipline reports."""
    project_id = "proj_l6f_b2"
    PlanningConditionsLedgerStore(tmp_path, project_id).lock_conditions(
        conditions={"max_far": 1.8, "min_green_ratio_pct": 35.0},
        locked_by="human_ui",
    )

    res = run_disciplinary_joint_review(
        parcel_ref="parcel_b2",
        project_dir=tmp_path,
        project_id=project_id,
        precomputed_receipts={
            "morphology": {
                "status": "ok",
                "morphology_score_0_100": 82.0,
                "target_min_green_ratio_pct": 12.0,  # looser than locked 35%
            },
        },
    )
    ud = next(r for r in res["discipline_reports"] if r["discipline_id"] == "urban_design_critic_reviewer")
    assert ud["receipts"]["target_min_green_ratio_pct"] == pytest.approx(35.0)

    # Standalone chief_planner_arbitration strictest cross-discipline resolution:
    # green targets: ti=20.0, ud=40.0, st=35.0 -> max=40.0 > effective=36.0 -> Conflict 1 fires!
    # far caps: st=2.5, rg=1.8 -> min=1.8 < break_even=2.1 -> Conflict 2 fires with locked_max_far=1.8!
    arb = chief_planner_arbitration([
        {
            "discipline_id": "statutory_zoning_reviewer",
            "status": "ok",
            "receipts": {"locked_max_far": 2.5, "locked_min_green_ratio_pct": 35.0},
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "urban_design_critic_reviewer",
            "status": "ok",
            "receipts": {"morphology_score_0_100": 80.0, "target_min_green_ratio_pct": 40.0},
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "transport_infra_reviewer",
            "status": "ok",
            "receipts": {
                "effective_green_ratio_pct": 36.0,
                "target_min_green_ratio_pct": 20.0,
                "green_audit_status": "ok",
            },
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "renewal_governance_reviewer",
            "status": "ok",
            "receipts": {
                "break_even_far": 2.1,
                "locked_max_far": 1.8,
                "feasible_under_locked_far": True,
            },
            "findings": [],
            "missing_inputs": [],
        },
    ])
    by_code = {c["code"]: c for c in arb["cross_discipline_conflicts"]}
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in by_code
    assert by_code["CONFLICT_PLAZA_VS_UNDERGROUND_GREEN"]["evidence"]["target_min_green_ratio_pct"] == pytest.approx(40.0)
    assert by_code["CONFLICT_PLAZA_VS_UNDERGROUND_GREEN"]["evidence"]["green_ratio_deficit_pct"] == pytest.approx(4.0)
    assert "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in by_code
    assert by_code["CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN"]["evidence"]["locked_max_far"] == pytest.approx(1.8)
    assert by_code["CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN"]["evidence"]["needed_extra_far"] == pytest.approx(0.3)
    assert "1.8" in arb["executive_summary"]
    assert "40%" in arb["executive_summary"]


def test_b3_upfront_container_validation_and_per_discipline_exception_isolation(monkeypatch: pytest.MonkeyPatch):
    """B3: Top-level container parameters are validated eagerly before ThreadPoolExecutor;
    unexpected per-discipline runtime errors isolate cleanly while StoreError & link errors re-raise."""
    import desktop.backend.harness_cognition.joint_review as jr_mod

    # 1. Eager container validation BEFORE launching workers
    called_worker = {"flag": False}
    orig_stat = jr_mod._run_statutory_zoning_reviewer

    def _spy_stat(**kwargs):
        called_worker["flag"] = True
        return orig_stat(**kwargs)

    monkeypatch.setattr(jr_mod, "_run_statutory_zoning_reviewer", _spy_stat)
    for bad_kwargs in (
        {"underground_params": "not_a_dict"},
        {"wind_params": ["not_a_dict"]},
        {"proforma_params": 42},
        {"e2sfca_params": "not_a_dict"},
        {"ownership_parcels": {"not": "a_list"}},
    ):
        with pytest.raises(ValueError):
            run_disciplinary_joint_review(**bad_kwargs)  # type: ignore[arg-type]
    assert called_worker["flag"] is False
    monkeypatch.setattr(jr_mod, "_run_statutory_zoning_reviewer", orig_stat)

    # 2. Per-discipline runtime exception is isolated while other 3 disciplines finish cleanly
    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    bldg = [
        {"building_id": "b1", "geometry": _rect_wgs(10.0, 10.0, 35.0, 25.0), "height_m": 12.0, "floors": 4},
        {"building_id": "b2", "geometry": _rect_wgs(65.0, 65.0, 90.0, 82.0), "height_m": 18.0, "floors": 6},
    ]

    def _boom_wind(*args, **kwargs):
        raise RuntimeError("transient solver crash")

    monkeypatch.setattr(jr_mod, "solve_wind_ventilation_corridor", _boom_wind)
    res_iso = run_disciplinary_joint_review(
        parcel_ref="parcel_b3_iso",
        parcel_geometry=parcel,
        buildings=bldg,
        wind_params={"prevailing_wind_dir_deg": 180.0},
        precomputed_receipts={
            "morphology": {"status": "ok", "morphology_score_0_100": 80.0},
            "renewal_governance": {"break_even_far": 1.2, "locked_max_far": 2.0, "feasible_under_locked_far": True},
        },
        planning_conditions={"max_far": 2.0, "max_height_m": 40.0},
        analysis_crs="EPSG:32650",
    )
    by_id = {r["discipline_id"]: r for r in res_iso["discipline_reports"]}
    assert by_id["statutory_zoning_reviewer"]["status"] == "ok"
    assert by_id["urban_design_critic_reviewer"]["status"] == "ok"
    assert by_id["renewal_governance_reviewer"]["status"] == "ok"
    ti_err = by_id["transport_infra_reviewer"]
    assert ti_err["status"] == "insufficient_data"
    assert ti_err["has_partial_insufficient_data"] is True
    assert ti_err["receipts"]["error_type"] == "RuntimeError"
    assert "transport_infra_reviewer_execution_error" in ti_err["missing_inputs"]
    assert any(f["code"] == "DISCIPLINE_EXECUTION_ERROR" for f in ti_err["findings"])
    assert res_iso["overall_verdict"] == "conditional_revision"

    # 3. Fail-closed StoreError and symlink/junction security ValueError MUST re-raise
    def _boom_store(**kwargs):
        raise StoreError("DISK_CORRUPT", status_code=500)

    monkeypatch.setattr(jr_mod, "_run_transport_infra_reviewer", _boom_store)
    with pytest.raises(StoreError) as exc_se:
        run_disciplinary_joint_review(parcel_ref="parcel_b3_se")
    assert exc_se.value.code == "DISK_CORRUPT"

    def _boom_link(**kwargs):
        raise ValueError("Unexpected project link")

    monkeypatch.setattr(jr_mod, "_run_transport_infra_reviewer", _boom_link)
    with pytest.raises(ValueError, match="Unexpected project link"):
        run_disciplinary_joint_review(parcel_ref="parcel_b3_link")


def test_b4_verifier5_4decimal_precision_and_active_contradiction_detection():
    """B4: Verifier-5 preserves 4-decimal boundary precision (1.804 vs 1.8, 34.996 vs 35, 0.504 vs 0.5)
    and actively detects contradictions instead of hardcoding contradiction_count=0."""
    from desktop.backend.harness_cognition.joint_review import _build_verifier5_executive_summary

    arb = chief_planner_arbitration([
        {
            "discipline_id": "statutory_zoning_reviewer",
            "status": "ok",
            "receipts": {"locked_max_far": 1.8, "locked_min_green_ratio_pct": 35.0},
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "urban_design_critic_reviewer",
            "status": "ok",
            "receipts": {"morphology_score_0_100": 78.5},
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "transport_infra_reviewer",
            "status": "blocked",
            "receipts": {
                "effective_green_ratio_pct": 34.996,
                "target_min_green_ratio_pct": 35.0,
                "green_audit_status": "blocked",
                "max_fai": 0.504,
                "stagnation_cell_count": 1,
                "wind_status": "blocked",
            },
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "renewal_governance_reviewer",
            "status": "blocked",
            "receipts": {
                "break_even_far": 1.804,
                "locked_max_far": 1.8,
                "feasible_under_locked_far": False,
            },
            "findings": [],
            "missing_inputs": [],
        },
    ])
    assert "1.804" in arb["executive_summary"]
    assert "34.996%" in arb["executive_summary"]
    assert "0.504" in arb["executive_summary"]
    assert arb["verifier5_audit"]["contradiction_count"] == 0

    # Active contradiction check: status="ok" with active conflict -> contradiction_count >= 1
    _, audit_ok_conflict = _build_verifier5_executive_summary(
        overall_verdict="approved_with_notes",
        status="ok",
        conflict_codes=["CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT"],
        grounded_metrics={"renewal_additional_capacity_needed": 50},
        units={},
    )
    assert audit_ok_conflict["contradiction_count"] >= 1

    # Active contradiction check: green conflict rendered with effective == target (35% < 35%)
    _, audit_green_eq = _build_verifier5_executive_summary(
        overall_verdict="rejected_redline_conflict",
        status="blocked",
        conflict_codes=["CONFLICT_PLAZA_VS_UNDERGROUND_GREEN"],
        grounded_metrics={
            "transport_effective_green_ratio_pct": 35.0,
            "transport_target_min_green_ratio_pct": 35.0,
        },
        units={
            "transport_effective_green_ratio_pct": "%",
            "transport_target_min_green_ratio_pct": "%",
        },
    )
    assert audit_green_eq["contradiction_count"] >= 1

    # Active contradiction check: proforma conflict rendered with break_even <= locked
    _, audit_far_eq = _build_verifier5_executive_summary(
        overall_verdict="rejected_redline_conflict",
        status="blocked",
        conflict_codes=["CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN"],
        grounded_metrics={"statutory_locked_max_far": 1.8, "renewal_break_even_far": 1.8},
        units={},
    )
    assert audit_far_eq["contradiction_count"] >= 1


def test_i5_context_buildings_filtered_before_morphology_critic(monkeypatch: pytest.MonkeyPatch):
    """I5: Off-site role='context' buildings are filtered out before calling evaluate_spatial_morphology_critic."""
    parcel = _rect_wgs(0.0, 0.0, 100.0, 100.0)
    prop_bldg = {"building_id": "p1", "geometry": _rect_wgs(15.0, 15.0, 45.0, 35.0), "height_m": 18.0, "role": "proposed"}
    ctx_bldg = {"building_id": "c1", "geometry": _rect_wgs(120.0, 15.0, 150.0, 35.0), "height_m": 24.0, "role": "context"}

    seen_ids: list[list[str]] = []
    fake_mod = types.ModuleType("desktop.backend.harness_cognition.pareto_critic")

    def _spy_critic(*, buildings, parcel_boundary=None, abutting_roads=None, btz_setback_m=6.0, crs="EPSG:4326", analysis_crs="auto"):
        seen_ids.append([b["building_id"] for b in buildings])
        return {
            "status": "ok",
            "morphology_score_0_100": 84.0,
            "subscores": {},
            "findings": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
        }

    fake_mod.evaluate_spatial_morphology_critic = _spy_critic  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "desktop.backend.harness_cognition.pareto_critic", fake_mod)

    # Mixed list: only proposed building forwarded
    res_mixed = run_disciplinary_joint_review(
        parcel_geometry=parcel,
        buildings=[prop_bldg, ctx_bldg],
        analysis_crs="EPSG:32650",
    )
    assert seen_ids == [["p1"]]
    ud_mixed = next(r for r in res_mixed["discipline_reports"] if r["discipline_id"] == "urban_design_critic_reviewer")
    assert ud_mixed["status"] == "ok"

    # Context-only list: critic NOT called, returns insufficient_data
    seen_ids.clear()
    res_ctx_only = run_disciplinary_joint_review(
        parcel_geometry=parcel,
        buildings=[ctx_bldg],
        analysis_crs="EPSG:32650",
    )
    assert seen_ids == []
    ud_ctx = next(r for r in res_ctx_only["discipline_reports"] if r["discipline_id"] == "urban_design_critic_reviewer")
    assert ud_ctx["status"] == "insufficient_data"
    assert ud_ctx["receipts"]["morphology_score_0_100"] is None


def test_i6_recompute_stale_derived_fields_and_reject_bool_capacity(tmp_path: Path):
    """I6: Recomputes stale green_ratio_deficit_pct & needed_extra_far after L6-A lock clamp,
    and strictly rejects bool / non-numeric strings for additional_capacity_needed."""
    project_id = "proj_l6f_i6"
    PlanningConditionsLedgerStore(tmp_path, project_id).lock_conditions(
        conditions={"max_far": 1.8, "min_green_ratio_pct": 35.0},
        locked_by="human_ui",
    )

    res = run_disciplinary_joint_review(
        parcel_ref="parcel_i6",
        project_dir=tmp_path,
        project_id=project_id,
        precomputed_receipts={
            "transport_infra": {
                "effective_green_ratio_pct": 22.0,
                "target_min_green_ratio_pct": 10.0,
                "green_ratio_deficit_pct": 0.0,  # stale before lock clamp
                "green_audit_status": "ok",
            },
            "renewal_governance": {
                "break_even_far": 2.3,
                "locked_max_far": 3.5,
                "needed_extra_far": 0.0,  # stale before lock clamp
                "feasible_under_locked_far": True,
                "overloaded_facility_ids": [],
                "additional_capacity_needed": True,  # bool must NOT coerce to 1.0!
            },
        },
    )
    ti = next(r for r in res["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    rg = next(r for r in res["discipline_reports"] if r["discipline_id"] == "renewal_governance_reviewer")
    assert ti["receipts"]["green_ratio_deficit_pct"] == pytest.approx(13.0)
    assert rg["receipts"]["needed_extra_far"] == pytest.approx(0.5)
    assert rg["receipts"]["additional_capacity_needed"] is None
    assert "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT" not in res["conflict_codes"]

    # Non-numeric string on additional_capacity_needed also rejected cleanly without crashing
    res_str = run_disciplinary_joint_review(
        parcel_ref="parcel_i6_str",
        precomputed_receipts={
            "renewal_governance": {
                "overloaded_facility_ids": [],
                "additional_capacity_needed": "not_a_number",
            }
        },
    )
    rg_str = next(r for r in res_str["discipline_reports"] if r["discipline_id"] == "renewal_governance_reviewer")
    assert rg_str["receipts"]["additional_capacity_needed"] is None
    assert "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT" not in res_str["conflict_codes"]


def test_i7_density_conflict_number_free_fallback_summary():
    """I7: CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI emits a number-free fallback sentence
    when triggered without numeric count/max_fai values."""
    arb = chief_planner_arbitration([
        {
            "discipline_id": "statutory_zoning_reviewer",
            "status": "blocked",
            "receipts": {
                "offsite_sunlight_status": "blocked",
                "offsite_sunlight_worsened_count": None,
            },
            "findings": [],
            "missing_inputs": [],
        },
        {
            "discipline_id": "urban_design_critic_reviewer",
            "status": "insufficient_data",
            "receipts": {},
            "findings": [],
            "missing_inputs": ["buildings"],
        },
        {
            "discipline_id": "transport_infra_reviewer",
            "status": "insufficient_data",
            "receipts": {},
            "findings": [],
            "missing_inputs": ["underground_params"],
        },
        {
            "discipline_id": "renewal_governance_reviewer",
            "status": "insufficient_data",
            "receipts": {},
            "findings": [],
            "missing_inputs": ["proforma_params"],
        },
    ])
    assert "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in arb["conflict_codes"]
    assert "日照" in arb["executive_summary"] or "风" in arb["executive_summary"]
    assert _extract_numeric_tokens(arb["executive_summary"]) == []
    assert arb["verifier5_audit"]["fabricated_number_count"] == 0
    assert arb["verifier5_audit"]["contradiction_count"] == 0


def test_m8_m9_m10_oversized_limit_bool_parcel_ref_and_none_fai_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """M8: >4300-digit limit string raises StoreError(400); M9: bool parcel_ref raises StoreError(400);
    M10: None max_fai/mean_fai in wind results do not raise TypeError during finding formatting."""
    import desktop.backend.harness_cognition.joint_review as jr_mod

    store = DisciplinaryReviewStore(tmp_path, "proj_l6f_minor")

    # M8: 5000-digit string must raise StoreError("INVALID_LIMIT", 400), NOT raw ValueError
    with pytest.raises(StoreError) as exc_m8:
        store.list_boards(limit="9" * 5000)  # type: ignore[arg-type]
    assert exc_m8.value.code == "INVALID_LIMIT"
    assert exc_m8.value.status_code == 400

    # M9: bool parcel_ref must raise StoreError("INVALID_PARCEL_REF", 400)
    with pytest.raises(StoreError) as exc_m9:
        store.save_board(parcel_ref=True, request_payload={}, result={})  # type: ignore[arg-type]
    assert exc_m9.value.code == "INVALID_PARCEL_REF"
    assert exc_m9.value.status_code == 400

    # M10: None max_fai (blocked) and None mean_fai (moderate) must not crash formatting
    monkeypatch.setattr(
        jr_mod,
        "solve_wind_ventilation_corridor",
        lambda *a, **kw: {
            "status": "blocked",
            "max_fai": None,
            "mean_fai": None,
            "stagnation_cell_count": 2,
            "ventilation_tier": "wind_blocking",
            "wind_blocking_building_ids": ["b1"],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
        },
    )
    res_blk = run_disciplinary_joint_review(wind_params={"prevailing_wind_dir_deg": 180.0})
    ti_blk = next(r for r in res_blk["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert ti_blk["status"] == "blocked"
    assert any(f["code"] == "WIND_VENTILATION_BLOCKED" for f in ti_blk["findings"])

    monkeypatch.setattr(
        jr_mod,
        "solve_wind_ventilation_corridor",
        lambda *a, **kw: {
            "status": "ok",
            "max_fai": None,
            "mean_fai": None,
            "stagnation_cell_count": 0,
            "ventilation_tier": "moderate",
            "wind_blocking_building_ids": [],
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
        },
    )
    res_mod = run_disciplinary_joint_review(wind_params={"prevailing_wind_dir_deg": 180.0})
    ti_mod = next(r for r in res_mod["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert ti_mod["status"] == "warning"
    assert any(f["code"] == "WIND_VENTILATION_MODERATE" for f in ti_mod["findings"])


def test_n1_n2_precomputed_shared_status_no_cross_subcheck_leakage():
    """N1 & N2: Parent/shared 'status' in nested or mixed flat precomputed_receipts never leaks across
    underground green, parking, wind, proforma, and E2SFCA subchecks or causes Verifier-5 contradictions."""
    # 1. N1a: Parking-only nested blocked underground (NO green_audit) must NOT fire green conflict
    res_park = run_disciplinary_joint_review(
        parcel_ref="parcel_n1_parking",
        precomputed_receipts={
            "transport_infra": {
                "underground": {
                    "status": "blocked",
                    "parking_audit": {
                        "status": "blocked",
                        "required_levels": 5,
                        "max_basement_levels": 3,
                    },
                    "violations": [
                        {"code": "BASEMENT_LEVELS_EXCEEDED", "message": "地下车库层数超限"}
                    ],
                }
            }
        },
    )
    ti_park = next(r for r in res_park["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert ti_park["status"] == "blocked"
    assert ti_park["receipts"]["parking_status"] == "blocked"
    assert ti_park["receipts"]["green_audit_status"] is None
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" not in res_park["conflict_codes"]
    assert res_park["verifier5_audit"]["contradiction_count"] == 0

    # 2. N1b: Mixed flat green-pass (40% >= 35%) + wind-blocked (max_fai=0.68) with shared status="blocked"
    res_g_ok_w_blk = run_disciplinary_joint_review(
        parcel_ref="parcel_n1_mixed_wind",
        precomputed_receipts={
            "transport_infra": {
                "effective_green_ratio_pct": 40.0,
                "target_min_green_ratio_pct": 35.0,
                "max_fai": 0.68,
                "status": "blocked",
            }
        },
    )
    ti_gw = next(r for r in res_g_ok_w_blk["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert ti_gw["status"] == "blocked"
    assert ti_gw["receipts"]["green_audit_status"] == "ok"
    assert ti_gw["receipts"]["wind_status"] == "blocked"
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" not in res_g_ok_w_blk["conflict_codes"]
    assert "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" in res_g_ok_w_blk["conflict_codes"]
    assert res_g_ok_w_blk["verifier5_audit"]["contradiction_count"] == 0

    # 3. N2a: Mixed flat green-blocked (20% < 35%) + wind-pass (max_fai=0.20, stag=0) with shared status="blocked"
    res_g_blk_w_ok = run_disciplinary_joint_review(
        parcel_ref="parcel_n2_mixed_green",
        precomputed_receipts={
            "transport_infra": {
                "effective_green_ratio_pct": 20.0,
                "target_min_green_ratio_pct": 35.0,
                "max_fai": 0.20,
                "stagnation_cell_count": 0,
                "status": "blocked",
            }
        },
    )
    ti_wg = next(r for r in res_g_blk_w_ok["discipline_reports"] if r["discipline_id"] == "transport_infra_reviewer")
    assert ti_wg["status"] == "blocked"
    assert ti_wg["receipts"]["green_audit_status"] == "blocked"
    assert ti_wg["receipts"]["wind_status"] == "ok"
    assert "CONFLICT_PLAZA_VS_UNDERGROUND_GREEN" in res_g_blk_w_ok["conflict_codes"]
    assert "CONFLICT_DENSITY_VS_OFFSITE_SUNLIGHT_OR_FAI" not in res_g_blk_w_ok["conflict_codes"]
    assert res_g_blk_w_ok["verifier5_audit"]["contradiction_count"] == 0

    # 4. N2b: Mixed flat proforma-blocked (2.4 > 1.8) + e2sfca-pass (0 overload/deficit) with shared status="blocked"
    res_pf_blk_e2_ok = run_disciplinary_joint_review(
        parcel_ref="parcel_n2_mixed_proforma",
        precomputed_receipts={
            "renewal_governance": {
                "break_even_far": 2.4,
                "locked_max_far": 1.8,
                "overloaded_facility_ids": [],
                "additional_capacity_needed": 0,
                "status": "blocked",
            }
        },
    )
    rg_pe = next(r for r in res_pf_blk_e2_ok["discipline_reports"] if r["discipline_id"] == "renewal_governance_reviewer")
    assert rg_pe["status"] == "blocked"
    assert rg_pe["receipts"]["proforma_status"] == "blocked"
    assert rg_pe["receipts"]["e2sfca_status"] == "ok"
    assert "CONFLICT_STATUTORY_CAP_VS_PROFORMA_BREAKEVEN" in res_pf_blk_e2_ok["conflict_codes"]
    assert "CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT" not in res_pf_blk_e2_ok["conflict_codes"]
    assert res_pf_blk_e2_ok["verifier5_audit"]["contradiction_count"] == 0


def test_joint_review_all_suggested_tools_are_registered_in_default_registry() -> None:
    from desktop.backend.harness_core.tool_packs import build_default_registry

    ext_reg = build_default_registry(include_extensions=True)
    registered_names = {t.name for t in ext_reg.list_tools()}

    # Trigger ALL 4 canonical cross-discipline conflicts simultaneously
    res = run_disciplinary_joint_review(
        parcel_ref="parcel_all_4_conflicts",
        precomputed_receipts={
            "statutory_zoning": {
                "status": "blocked",
                "locked_max_far": 1.8,
                "locked_min_green_ratio_pct": 35.0,
                "offsite_sunlight_status": "blocked",
                "offsite_blocked_count": 2,
                "sunlight_status": "ok",
                "fire_status": "ok",
            },
            "urban_design_critic": {
                "status": "warning",
                "morphology_score_0_100": 62.0,
                "actual_green_ratio_pct": 22.0,
                "target_min_green_ratio_pct": 35.0,
            },
            "transport_infra": {
                "status": "blocked",
                "effective_green_ratio_pct": 22.0,
                "target_min_green_ratio_pct": 35.0,
                "green_ratio_deficit_pct": 13.0,
                "min_soil_depth_m_needed": 1.5,
                "basement_shrink_m2_needed": 850.0,
                "max_fai": 0.68,
                "stagnation_cell_count": 4,
            },
            "renewal_governance": {
                "status": "blocked",
                "break_even_far": 2.4,
                "locked_max_far": 1.8,
                "feasible_under_locked_far": False,
                "needed_extra_far": 0.6,
                "overloaded_facility_ids": ["school_01"],
                "deficit_parcel_ids": ["parcel_all_4_conflicts"],
                "additional_capacity_needed": 120,
            },
        },
    )

    assert len(res["cross_discipline_conflicts"]) == 4
    conflict_tools = {
        c["code"]: c["suggested_tool"]
        for c in res["cross_discipline_conflicts"]
    }
    assert conflict_tools["CONFLICT_PLAZA_VS_UNDERGROUND_GREEN"] == "evaluate_underground_space_and_green_discount"
    assert conflict_tools["CONFLICT_CAPACITY_VS_E2SFCA_DEFICIT"] == "evaluate_facility_supply_demand_e2sfca"

    for c in res["cross_discipline_conflicts"]:
        st = c.get("suggested_tool")
        if st is not None:
            assert st in registered_names, f"Unregistered conflict suggested_tool: {st}"

    for act in res["prioritized_remediation_actions"]:
        st = act.get("suggested_tool")
        if st is not None:
            assert st in registered_names, f"Unregistered remediation suggested_tool: {st}"
