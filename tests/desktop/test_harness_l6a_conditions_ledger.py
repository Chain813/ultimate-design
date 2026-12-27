"""TDD tests for L6-A Task 1: Local zero-outbound planning conditions extractor,
human-only lock ledger, context building sensitivity overrides, and S4/SP2 hard-clamping.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
import time
from unittest.mock import patch

from docx import Document
import pytest

from desktop.backend import project_materials as pm
from desktop.backend.harness_planning.conditions_ledger import (
    ALLOWED_SENSITIVITIES,
    ContextBuildingOverrideStore,
    PlanningConditionsLedgerStore,
    extract_conditions_from_project_materials,
    normalize_conditions_dict,
    resolve_effective_planning_conditions,
    resolve_project_dir_readonly,
)
from desktop.backend.harness_s4.engine import (
    evaluate_massing_comparison,
    propose_massing_params_with_deepseek,
)
from desktop.backend.harness_sp1.store import StoreError
from desktop.backend.harness_sp2.rules_engine import evaluate_rules_and_rag
from src.core import runtime_adapter, spatial_engine_v2 as spatial

PID = "l6a_cond_site"

PARCEL_RECT = {
    "type": "Polygon",
    "coordinates": [[
        [104.0820, 30.6690],
        [104.0832, 30.6690],
        [104.0832, 30.6699],
        [104.0820, 30.6699],
        [104.0820, 30.6690],
    ]],
}


def _make_docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture
def project_env(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    engine = spatial.SpatialEngineV2(root)
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    folder = engine._project_dir(PID)
    folder.mkdir(parents=True, exist_ok=True)
    ws_sentinel = folder / "workspace.duckdb"
    ws_sentinel.write_bytes(b"workspace-sentinel-immutable")
    ws_sha_before = sha256(ws_sentinel.read_bytes()).hexdigest()
    yield engine, folder, ws_sentinel, ws_sha_before
    assert sha256(ws_sentinel.read_bytes()).hexdigest() == ws_sha_before


def test_local_docx_extraction_zero_outbound_exact_offsets_and_materials_immutable(project_env, monkeypatch):
    engine, folder, _ws, _ws_sha = project_env

    raw_docx = _make_docx([
        "某市自然资源和规划局 规划条件通知书",
        "一、用地性质及用地代码：R21（二类居住用地）。",
        "二、开发强度：容积率不大于 2.20，容积率不低于 1.00；建筑密度不超过 32.5%；绿地率不低于 35%。",
        "三、空间控制：建筑限高 24 米，建筑退规划道路红线不少于 8 米。",
        "四、配套设施：机动车停车位不少于 1.2 个/100㎡；配建幼儿园不少于 3200 ㎡，社区养老服务用房不少于 500 平方米，社区服务用房不少于 600 ㎡，卫生服务站不少于 200 ㎡。",
        "五、更新属性：本地块纳入城市更新旧改及旧区改建统筹范围。",
    ])
    receipt = pm.access(engine, PID, upload=("规划条件通知书.docx", raw_docx))
    pm_db_path = folder / pm.DB
    assert pm_db_path.exists()
    pm_sha_before = sha256(pm_db_path.read_bytes()).hexdigest()

    def _forbid_network(*args, **kwargs):
        pytest.fail("Extractor must be 100% local zero-outbound")

    monkeypatch.setattr("urllib.request.urlopen", _forbid_network)
    monkeypatch.setattr("http.client.HTTPSConnection", _forbid_network)
    monkeypatch.setattr("requests.sessions.Session.request", _forbid_network)

    res = extract_conditions_from_project_materials(engine, PID)

    assert res["status"] == "ok"
    assert res["outbound_bytes"] == 0
    assert res["scanned_materials"] == 1
    assert res["matched_field_count"] >= 11

    cond = res["conditions"]
    assert cond["landuse_code"] == "R21"
    assert cond["max_far"] == 2.2
    assert cond["min_far"] == 1.0
    assert cond["max_density_pct"] == 32.5
    assert cond["min_green_ratio_pct"] == 35.0
    assert cond["max_height_m"] == 24.0
    assert cond["min_setback_m"] == 8.0
    assert cond["parking_per_100m2"] == 1.2
    assert cond["required_facilities_m2"] == {
        "kindergarten_m2": 3200.0,
        "elderly_care_m2": 500.0,
        "community_center_m2": 600.0,
        "health_station_m2": 200.0,
    }
    assert cond["is_old_city_renewal"] is True
    # Unmentioned fields remain None, NEVER substituted with 0 or False
    assert cond["allow_pops_bonus"] is None
    assert cond["protected_heritage_notes"] is None

    # Exact char-offset provenance check against immutable Preview.blocks
    preview = pm.access(engine, PID, material_id=receipt.item.id)
    blocks_by_num = {b.number: b.text for b in preview.blocks}
    assert len(res["provenance"]) >= 11
    for p in res["provenance"]:
        block_text = blocks_by_num[p["block_number"]]
        assert block_text[p["char_start"]:p["char_end"]] == p["raw_match"]
        assert p["material_id"] == receipt.item.id
        assert p["material_name"] == "规划条件通知书.docx"
        assert p["material_sha256"] == receipt.item.sha256
        assert len(p["excerpt"]) <= 220
        assert p["raw_match"] in p["excerpt"]

    # project-materials.duckdb must remain 0-byte mutated (identical SHA-256)
    assert sha256(pm_db_path.read_bytes()).hexdigest() == pm_sha_before


def test_bilingual_english_zoning_brief_extraction_and_empty_insufficient_data(project_env, monkeypatch):
    engine, _folder, _ws, _ws_sha = project_env

    # Empty catalog -> insufficient_data, zero outbound
    empty_res = extract_conditions_from_project_materials(engine, PID)
    assert empty_res["status"] == "insufficient_data"
    assert empty_res["outbound_bytes"] == 0
    assert empty_res["scanned_materials"] == 0
    assert empty_res["matched_field_count"] == 0
    assert empty_res["conditions"]["max_far"] is None
    assert empty_res["conditions"]["max_height_m"] is None

    raw_en = _make_docx([
        "Downtown Parcel Zoning Brief",
        "Zoning Code: C2-M",
        "Intensity Controls: FAR <= 3.0; FAR >= 1.2; Building Coverage <= 40%; Green Ratio >= 30%.",
        "Envelope Controls: Max Height 60m; Setback >= 10m.",
    ])
    receipt = pm.access(engine, PID, upload=("zoning_brief_en.docx", raw_en))

    def _forbid_network(*args, **kwargs):
        pytest.fail("Zero outbound network allowed")

    monkeypatch.setattr("urllib.request.urlopen", _forbid_network)

    res = extract_conditions_from_project_materials(engine, PID, material_ids=[receipt.item.id])
    assert res["status"] == "ok"
    assert res["outbound_bytes"] == 0
    assert res["scanned_materials"] == 1

    cond = res["conditions"]
    assert cond["landuse_code"] == "C2-M"
    assert cond["max_far"] == 3.0
    assert cond["min_far"] == 1.2
    assert cond["max_density_pct"] == 40.0
    assert cond["min_green_ratio_pct"] == 30.0
    assert cond["max_height_m"] == 60.0
    assert cond["min_setback_m"] == 10.0
    assert cond["parking_per_100m2"] is None
    assert cond["is_old_city_renewal"] is None


def test_normalize_conditions_validation_and_missing_never_zero():
    empty = normalize_conditions_dict({})
    assert empty["max_far"] is None
    assert empty["min_far"] is None
    assert empty["max_density_pct"] is None
    assert empty["min_green_ratio_pct"] is None
    assert empty["max_height_m"] is None
    assert empty["min_setback_m"] is None
    assert empty["parking_per_100m2"] is None
    assert empty["road_setbacks_m"] == {}
    assert empty["required_facilities_m2"] == {}
    assert empty["is_old_city_renewal"] is None
    assert empty["allow_pops_bonus"] is None

    norm = normalize_conditions_dict({"landuse_code": "  r21  ", "max_far": 2.5, "min_far": 1.2})
    assert norm["landuse_code"] == "R21"
    assert norm["max_far"] == 2.5
    assert norm["min_far"] == 1.2

    with pytest.raises(ValueError):
        normalize_conditions_dict({"max_far": 35.0})
    with pytest.raises(ValueError):
        normalize_conditions_dict({"max_height_m": 1.0})
    with pytest.raises(ValueError):
        normalize_conditions_dict({"max_density_pct": 120.0})
    with pytest.raises(ValueError):
        normalize_conditions_dict({"min_green_ratio_pct": -5.0})
    with pytest.raises(ValueError):
        normalize_conditions_dict({"min_far": 3.0, "max_far": 2.0})
    with pytest.raises(ValueError):
        normalize_conditions_dict({"max_far": True})


def test_ledger_draft_lock_post_lock_draft_and_unlock_lifecycle(project_env):
    _engine, folder, _ws, _ws_sha = project_env
    store = PlanningConditionsLedgerStore(folder, PID)

    assert store.get_locked() is None
    assert store.get_latest_draft() is None
    assert store.get_state()["history_count"] == 0

    # 1. Draft does NOT enforce until human lock
    d1 = store.save_draft(
        conditions={"max_far": 2.2, "max_height_m": 24.0},
        provenance=[{"field": "max_far", "value": 2.2}],
        note="自动抽取草稿",
    )
    assert d1["revision"] == 1
    assert d1["status"] == "draft"
    assert d1["locked_by"] is None
    assert len(d1["conditions_digest"]) == 64
    assert store.get_locked() is None

    eff_draft, meta_draft = resolve_effective_planning_conditions(folder, PID, {"max_far": 4.0})
    assert meta_draft["locked_active"] is False
    assert meta_draft["locked_condition_enforced"] is False
    assert eff_draft["max_far"] == 4.0

    # 2. Human lock activates enforcement
    lk = store.lock_conditions(
        conditions={"max_far": 2.2, "max_height_m": 24.0, "min_setback_m": 8.0},
        note="人工核对规划条件通知书并锁定",
    )
    assert lk["revision"] == 2
    assert lk["status"] == "locked"
    assert lk["locked_by"] == "human_ui"
    assert store.get_locked()["revision"] == 2

    # 3. Saving a new draft AFTER locking MUST NOT deactivate the active lock
    d2 = store.save_draft(
        conditions={"max_far": 5.0, "max_height_m": 80.0},
        note="新抽取草稿（待核对）",
    )
    assert d2["revision"] == 3
    assert d2["status"] == "draft"
    assert d2["locked_by"] is None

    active_lock = store.get_locked()
    assert active_lock is not None
    assert active_lock["revision"] == 2
    assert active_lock["conditions"]["max_far"] == 2.2
    assert store.get_latest_draft()["revision"] == 3
    assert store.get_state()["history_count"] == 3

    eff_locked, meta_locked = resolve_effective_planning_conditions(folder, PID, {"max_far": 4.0})
    assert meta_locked["locked_active"] is True
    assert meta_locked["locked_revision"] == 2
    assert eff_locked["max_far"] == 2.2

    # 4. Unlocking clears active lock cleanly with full audit trail
    unlk = store.unlock_conditions(note="规划条件调整需重新锁定")
    assert unlk["revision"] == 4
    assert unlk["status"] == "unlocked"
    assert unlk["locked_by"] == "human_ui"
    assert store.get_locked() is None
    assert store.get_state()["history_count"] == 4

    eff_after, meta_after = resolve_effective_planning_conditions(folder, PID, {"max_far": 4.0})
    assert meta_after["locked_active"] is False
    assert eff_after["max_far"] == 4.0


def test_hard_clamping_clamps_looser_and_preserves_stricter_subtargets(project_env):
    _engine, folder, _ws, _ws_sha = project_env
    store = PlanningConditionsLedgerStore(folder, PID)
    lk = store.lock_conditions(conditions={
        "landuse_code": "R21",
        "max_far": 2.2,
        "min_far": 1.0,
        "max_density_pct": 30.0,
        "min_green_ratio_pct": 35.0,
        "max_height_m": 24.0,
        "min_setback_m": 8.0,
        "parking_per_100m2": 1.2,
        "road_setbacks_m": {"arterial": 10.0, "local": 5.0},
        "required_facilities_m2": {"kindergarten_m2": 3200.0},
        "is_old_city_renewal": True,
        "allow_pops_bonus": False,
    })

    # Looser caller values MUST be hard-clamped
    looser_eff, looser_meta = resolve_effective_planning_conditions(folder, PID, {
        "landuse_code": "B1",
        "max_far": 4.0,
        "min_far": 0.5,
        "max_density_pct": 45.0,
        "min_green_ratio_pct": 20.0,
        "max_height_m": 50.0,
        "min_setback_m": 4.0,
        "parking_per_100m2": 0.6,
        "road_setbacks_m": {"arterial": 6.0},
        "required_facilities_m2": {"kindergarten_m2": 1800.0},
        "is_old_city_renewal": False,
        "allow_pops_bonus": True,
    })
    assert looser_meta["locked_active"] is True
    assert looser_meta["locked_condition_enforced"] is True
    assert looser_meta["locked_revision"] == lk["revision"]
    assert looser_meta["conditions_digest"] == lk["conditions_digest"]
    assert looser_eff["max_far"] == 2.2
    assert looser_eff["min_far"] == 1.0
    assert looser_eff["max_density_pct"] == 30.0
    assert looser_eff["min_green_ratio_pct"] == 35.0
    assert looser_eff["max_height_m"] == 24.0
    assert looser_eff["min_setback_m"] == 8.0
    assert looser_eff["parking_per_100m2"] == 1.2
    assert looser_eff["landuse_code"] == "R21"
    assert looser_eff["is_old_city_renewal"] is True
    assert looser_eff["allow_pops_bonus"] is False
    assert looser_eff["road_setbacks_m"] == {"arterial": 10.0, "local": 5.0}
    assert looser_eff["required_facilities_m2"] == {"kindergarten_m2": 3200.0}
    assert {
        "max_far", "min_far", "max_density_pct", "min_green_ratio_pct",
        "max_height_m", "min_setback_m", "parking_per_100m2",
        "landuse_code", "is_old_city_renewal", "allow_pops_bonus",
    } <= set(looser_meta["clamped_fields"])

    # Stricter exploratory sub-targets MUST be preserved
    stricter_eff, stricter_meta = resolve_effective_planning_conditions(folder, PID, {
        "max_far": 1.8,
        "min_far": 1.3,
        "max_density_pct": 25.0,
        "min_green_ratio_pct": 42.0,
        "max_height_m": 18.0,
        "min_setback_m": 12.0,
        "parking_per_100m2": 1.5,
        "road_setbacks_m": {"arterial": 14.0, "collector": 7.0},
        "required_facilities_m2": {"kindergarten_m2": 3600.0, "elderly_care_m2": 500.0},
    })
    assert stricter_meta["locked_active"] is True
    assert stricter_meta["clamped_fields"] == []
    assert stricter_eff["max_far"] == 1.8
    assert stricter_eff["min_far"] == 1.3
    assert stricter_eff["max_density_pct"] == 25.0
    assert stricter_eff["min_green_ratio_pct"] == 42.0
    assert stricter_eff["max_height_m"] == 18.0
    assert stricter_eff["min_setback_m"] == 12.0
    assert stricter_eff["parking_per_100m2"] == 1.5
    assert stricter_eff["landuse_code"] == "R21"
    assert stricter_eff["road_setbacks_m"] == {"arterial": 14.0, "local": 5.0, "collector": 7.0}
    assert stricter_eff["required_facilities_m2"] == {"kindergarten_m2": 3600.0, "elderly_care_m2": 500.0}


def test_sp2_and_s4_enforce_locked_max_far_override(project_env, monkeypatch):
    engine, folder, _ws, _ws_sha = project_env
    store = PlanningConditionsLedgerStore(folder, PID)
    lk = store.lock_conditions(conditions={
        "max_far": 2.20,
        "max_density_pct": 45.0,
        "max_height_m": 30.0,
        "min_setback_m": 6.0,
    })

    # 1. SP2 evaluate_rules_and_rag clamps caller max_far=4.0 down to locked 2.20
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
        sp2_res = evaluate_rules_and_rag(
            engine,
            PID,
            skill_id="massing_study",
            metrics={"far": 2.8, "height_m": 22.0},
            planning_conditions={"max_far": 4.0, "max_height_m": 60.0},
        )
    assert sp2_res["locked_conditions_meta"]["locked_active"] is True
    assert sp2_res["locked_conditions_meta"]["locked_revision"] == lk["revision"]
    assert "max_far" in sp2_res["locked_conditions_meta"]["clamped_fields"]
    assert "max_height_m" in sp2_res["locked_conditions_meta"]["clamped_fields"]
    by_rule = {r["rule_id"]: r for r in sp2_res["rule_results"]}
    assert by_rule["R_PLAN_FAR"]["threshold_value"] == 2.2
    assert by_rule["R_PLAN_FAR"]["status"] == "blocked"
    assert by_rule["R_PLAN_FAR"]["delta"] == 0.6
    assert by_rule["R_PLAN_HEIGHT"]["threshold_value"] == 30.0
    assert by_rule["R_PLAN_HEIGHT"]["status"] == "ok"

    # 2. S4 evaluate_massing_comparison clamps caller max_far=4.0 down to locked 2.20
    #    Variant A produces FAR ~2.7-3.0 (> 2.20 locked, < 4.0 caller) -> MUST be blocked by R_PLAN_FAR against 2.2!
    variant_a_over_locked = {
        "layout_type": "courtyard",
        "orientation_deg": 0.0,
        "setback_m": 6.5,
        "podium_floors": 0,
        "main_floors": 8,
        "stepped_high_floors": 8,
        "floor_height_m": 3.5,  # 28.0m <= 30.0m locked
        "coverage_target_pct": 40.0,  # ~0.38 * 8 ~= 3.0 FAR (> 2.2 locked, < 4.0 caller)
        "green_open_ratio_pct": 30.0,
    }
    variant_b_ok = {
        "layout_type": "point_towers",
        "orientation_deg": 0.0,
        "setback_m": 6.5,
        "podium_floors": 0,
        "main_floors": 5,
        "stepped_high_floors": 5,
        "floor_height_m": 3.5,
        "coverage_target_pct": 25.0,
        "green_open_ratio_pct": 40.0,
    }
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
        s4_res = evaluate_massing_comparison(
            engine,
            PID,
            PARCEL_RECT,
            "plot_1",
            "核心地块",
            {"max_far": 4.0, "max_height_m": 60.0, "min_setback_m": 3.0},
            variant_a_over_locked,
            variant_b_ok,
            auto_repair=False,
            include_rag=True,
        )
    assert s4_res["locked_conditions_meta"]["locked_active"] is True
    assert {"max_far", "max_height_m", "min_setback_m"} <= set(s4_res["locked_conditions_meta"]["clamped_fields"])
    assert s4_res["conditions"]["max_far"] == 2.2
    assert s4_res["conditions"]["max_height_m"] == 30.0
    assert s4_res["conditions"]["min_setback_m"] == 6.0
    assert s4_res["variant_a"]["metrics"]["far"] > 2.2
    assert s4_res["variant_a"]["metrics"]["far"] < 4.0
    assert s4_res["variant_a"]["status"] == "blocked"
    far_violations = [v for v in s4_res["variant_a"]["violations"] if v["rule_id"] == "R_PLAN_FAR"]
    assert len(far_violations) == 1
    assert far_violations[0]["limit"] == 2.2
    assert s4_res["normative_check_a"]["status"] == "blocked"

    # 3. S4 propose_massing_params_with_deepseek also clamps conditions sent to DeepSeek
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-l6a-key")
    with patch("http.client.HTTPSConnection") as https:
        resp = https.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "variant_a": {
                            "layout_type": "courtyard",
                            "orientation_deg": 0,
                            "setback_m": 6.0,
                            "podium_floors": 0,
                            "main_floors": 4,
                            "stepped_high_floors": 5,
                            "floor_height_m": 3.5,
                            "coverage_target_pct": 28.0,
                            "green_open_ratio_pct": 35.0,
                            "program_mix": {"residential_pct": 50, "commercial_pct": 30, "public_service_pct": 20},
                            "rationale": "围合院落组织公共绿院。",
                        },
                        "variant_b": {
                            "layout_type": "point_towers",
                            "orientation_deg": 15,
                            "setback_m": 6.0,
                            "podium_floors": 0,
                            "main_floors": 5,
                            "stepped_high_floors": 6,
                            "floor_height_m": 3.5,
                            "coverage_target_pct": 24.0,
                            "green_open_ratio_pct": 40.0,
                            "program_mix": {"residential_pct": 60, "commercial_pct": 20, "public_service_pct": 20},
                            "rationale": "点式布局打通南北通风廊道。",
                        },
                    }),
                },
            }],
        }).encode("utf-8")
        prop = propose_massing_params_with_deepseek(
            PARCEL_RECT,
            {"max_far": 4.0, "max_height_m": 60.0},
            opt_in=True,
            public_data=True,
            folder=folder,
            project_id=PID,
        )
        assert prop["locked_conditions_meta"]["locked_active"] is True
        assert "max_far" in prop["locked_conditions_meta"]["clamped_fields"]
        sent_body = json.loads(https.return_value.request.call_args[0][2].decode("utf-8"))
        user_payload = json.loads(sent_body["messages"][1]["content"])
        assert user_payload["planning_conditions"]["max_far"] == 2.2
        assert user_payload["planning_conditions"]["max_height_m"] == 30.0
        assert user_payload["planning_conditions"]["min_setback_m"] == 6.0
        assert user_payload["planning_conditions"]["max_density_pct"] == 45.0


def test_context_building_override_store_upsert_and_validation(project_env):
    _engine, folder, _ws, _ws_sha = project_env
    store = ContextBuildingOverrideStore(folder, PID)
    assert ALLOWED_SENSITIVITIES == frozenset({"residential", "special_sensitive", "commercial_exempt"})
    assert store.list_overrides() == []
    assert store.get_overrides_map() == {}

    rows = store.upsert_overrides([
        {"building_id": "bldg_01", "sensitivity": "residential", "note": "南侧现状住宅"},
        {"building_id": "bldg_02", "sensitivity": "special_sensitive", "note": "小学教学楼"},
        {"building_id": "bldg_03", "sensitivity": "commercial_exempt"},
    ])
    assert len(rows) == 3
    omap = store.get_overrides_map()
    assert omap["bldg_01"]["sensitivity"] == "residential"
    assert omap["bldg_01"]["verified_by"] == "human_ui"
    assert omap["bldg_02"]["sensitivity"] == "special_sensitive"
    assert omap["bldg_02"]["note"] == "小学教学楼"
    assert omap["bldg_03"]["sensitivity"] == "commercial_exempt"

    # Update existing building_id in-place
    updated = store.upsert_overrides([
        {"building_id": "bldg_01", "sensitivity": "commercial_exempt", "note": "实勘确认为商业办公"},
    ], verified_by="planner_li")
    assert len(updated) == 3
    omap2 = store.get_overrides_map()
    assert omap2["bldg_01"]["sensitivity"] == "commercial_exempt"
    assert omap2["bldg_01"]["verified_by"] == "planner_li"

    # Reject invalid sensitivity without corrupting stored rows
    with pytest.raises((StoreError, ValueError)):
        store.upsert_overrides([
            {"building_id": "bldg_99", "sensitivity": "invalid_kind"},
        ])
    assert len(store.list_overrides()) == 3


def test_extractor_long_excerpt_cap_no_match_and_facility_boundary_guard(project_env, monkeypatch):
    engine, _folder, _ws, _ws_sha = project_env

    def _forbid_network(*args, **kwargs):
        pytest.fail("Zero outbound allowed")

    monkeypatch.setattr("urllib.request.urlopen", _forbid_network)

    # 1. Document with zero planning condition keywords -> insufficient_data
    no_match_doc = _make_docx(["本项目区位交通优势明显，现状道路骨架完整，具体控规指标待自然资源局正式函件确认。"])
    r_empty = pm.access(engine, PID, upload=("site_intro.docx", no_match_doc))
    res_empty = extract_conditions_from_project_materials(engine, PID, material_ids=[r_empty.item.id])
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "NO_CONDITIONS_MATCHED"
    assert res_empty["outbound_bytes"] == 0
    assert res_empty["scanned_materials"] == 1
    assert res_empty["matched_field_count"] == 0

    # 2. Long paragraph (> 400 chars) + unquantified kindergarten before quantified community center
    long_prefix = "本片区位于城市中心更新重点片区，整体空间格局兼顾历史文脉与现代公共服务配置要求。" * 6
    long_suffix = "同时应结合慢行系统与街道界面控制导则统筹实施，严禁突破各项强制性管控要求。" * 6
    tricky_doc = _make_docx([
        f"{long_prefix}容积率不大于 2.40。配建幼儿园（6班），社区服务用房不少于 600 ㎡。{long_suffix}",
    ])
    r_tricky = pm.access(engine, PID, upload=("tricky_conditions.docx", tricky_doc))
    res_tricky = extract_conditions_from_project_materials(engine, PID, material_ids=[r_tricky.item.id])
    assert res_tricky["status"] == "ok"
    assert res_tricky["conditions"]["max_far"] == 2.4
    # Kindergarten had no m² area -> must NOT steal 600 from community_center_m2
    assert res_tricky["conditions"]["required_facilities_m2"] == {"community_center_m2": 600.0}
    for p in res_tricky["provenance"]:
        assert len(p["excerpt"]) <= 220
        assert p["raw_match"] in p["excerpt"]


def test_extractor_redos_adversarial_200k_block_completes_under_half_second(project_env, monkeypatch):
    engine, _folder, _ws, _ws_sha = project_env

    def _forbid_network(*args, **kwargs):
        pytest.fail("Zero outbound allowed")

    monkeypatch.setattr("urllib.request.urlopen", _forbid_network)

    adversarial = "Setback min" + (" " * 100_000) + ("9" * 99_900) + "X"
    raw_doc = _make_docx([adversarial])
    receipt = pm.access(engine, PID, upload=("adversarial_redos.docx", raw_doc))

    t0 = time.perf_counter()
    res = extract_conditions_from_project_materials(engine, PID, material_ids=[receipt.item.id])
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.5, f"ReDoS regression: extraction took {elapsed:.3f}s"
    assert res["status"] == "insufficient_data"
    assert res["outbound_bytes"] == 0


def test_subkey_canonicalization_non_string_resilience_and_string_coercion(project_env):
    _engine, folder, _ws, _ws_sha = project_env

    # normalize_conditions_dict preserves max() on case-colliding road_setbacks_m keys
    norm = normalize_conditions_dict({"road_setbacks_m": {"Arterial": 12.0, "arterial": 6.0}})
    assert norm["road_setbacks_m"] == {"arterial": 12.0}

    store = PlanningConditionsLedgerStore(folder, PID)
    store.lock_conditions(conditions={
        "max_far": 2.2,
        "min_setback_m": 8.0,
        "road_setbacks_m": {"arterial": 10.0},
        "required_facilities_m2": {"kindergarten_m2": 3200.0},
        "protected_heritage_notes": "保护名录历史建筑不得拆除",
    })

    # Uppercase / trailing-space caller subkeys MUST clamp and never bypass
    eff_upper, meta_upper = resolve_effective_planning_conditions(
        folder, PID, {"road_setbacks_m": {"Arterial": 3.0}},
    )
    assert eff_upper["road_setbacks_m"] == {"arterial": 10.0}
    assert "road_setbacks_m" in meta_upper["clamped_fields"]

    eff_space, meta_space = resolve_effective_planning_conditions(
        folder, PID, {"road_setbacks_m": {"arterial ": 3.0}},
    )
    assert eff_space["road_setbacks_m"] == {"arterial": 10.0}
    assert "road_setbacks_m" in meta_space["clamped_fields"]

    # Non-string key {1: 3.0} MUST NOT raise TypeError
    eff_int_key, meta_int_key = resolve_effective_planning_conditions(
        folder, PID, {"road_setbacks_m": {1: 3.0}},
    )
    assert eff_int_key["road_setbacks_m"] == {"1": 3.0, "arterial": 10.0}
    assert "road_setbacks_m" not in meta_int_key["clamped_fields"]

    # Duplicate canonical keys aggregate with max(), while recording clamp if any raw value < locked
    eff_dup, meta_dup = resolve_effective_planning_conditions(
        folder, PID, {"road_setbacks_m": {"Arterial": 3.0, "arterial ": 14.0}},
    )
    assert eff_dup["road_setbacks_m"] == {"arterial": 14.0}
    assert "road_setbacks_m" in meta_dup["clamped_fields"]

    # required_facilities_m2 whitespace & case canonicalization + non-numeric resilience
    eff_fac, meta_fac = resolve_effective_planning_conditions(
        folder, PID, {"required_facilities_m2": {" kindergarten_m2 ": "1800", 2: "bad"}},
    )
    assert eff_fac["required_facilities_m2"] == {"kindergarten_m2": 3200.0}
    assert "required_facilities_m2" in meta_fac["clamped_fields"]

    eff_fac_case, meta_fac_case = resolve_effective_planning_conditions(
        folder, PID, {"required_facilities_m2": {"Kindergarten_M2": 1800.0}},
    )
    assert eff_fac_case["required_facilities_m2"] == {"kindergarten_m2": 3200.0}
    assert "required_facilities_m2" in meta_fac_case["clamped_fields"]
    assert normalize_conditions_dict({"required_facilities_m2": {"Kindergarten_M2": 3200.0}})["required_facilities_m2"] == {
        "kindergarten_m2": 3200.0,
    }

    # Numeric strings & whitespace-only protected_heritage_notes
    eff_str, meta_str = resolve_effective_planning_conditions(
        folder,
        PID,
        {"max_far": "4.0", "min_setback_m": "12.5", "protected_heritage_notes": "   "},
    )
    assert eff_str["max_far"] == 2.2
    assert eff_str["min_setback_m"] == 12.5
    assert eff_str["protected_heritage_notes"] == "保护名录历史建筑不得拆除"
    assert "max_far" in meta_str["clamped_fields"]
    assert "min_setback_m" not in meta_str["clamped_fields"]


def test_cross_clause_number_theft_prevention_and_provenance_dedup_and_drop(project_env, monkeypatch):
    engine, _folder, _ws, _ws_sha = project_env

    def _forbid_network(*args, **kwargs):
        pytest.fail("Zero outbound allowed")

    monkeypatch.setattr("urllib.request.urlopen", _forbid_network)

    cases = [
        (
            "clause_1.docx",
            "容积率不大于3.5，建筑退红线不小于3米。",
            {"max_far": 3.5, "min_far": None, "min_setback_m": 3.0, "max_height_m": None},
        ),
        (
            "clause_2.docx",
            "容积率不低于1.0，建筑限高不超过18米。",
            {"min_far": 1.0, "max_far": None, "max_height_m": 18.0, "min_setback_m": None},
        ),
        (
            "clause_3.docx",
            "FAR <= 4.0, Setback >= 3m.",
            {"max_far": 4.0, "min_far": None, "min_setback_m": 3.0, "max_height_m": None},
        ),
        (
            "clause_4.docx",
            "建筑限高待定，建筑退红线不小于 8 米。",
            {"max_height_m": None, "min_setback_m": 8.0, "max_far": None, "min_far": None},
        ),
        (
            "clause_5.docx",
            "容积率不低于1.0，不大于2.2。",
            {"min_far": 1.0, "max_far": 2.2, "max_height_m": None, "min_setback_m": None},
        ),
        (
            "clause_6_en_periods.docx",
            "Max FAR <= 3.0. Min FAR >= 1.2.",
            {"max_far": 3.0, "min_far": 1.2, "max_height_m": None, "min_setback_m": None},
        ),
    ]
    for fname, text, expected in cases:
        rec = pm.access(engine, PID, upload=(fname, _make_docx([text])))
        res = extract_conditions_from_project_materials(engine, PID, material_ids=[rec.item.id])
        assert res["status"] == "ok", f"{fname}: {res}"
        for k, v in expected.items():
            assert res["conditions"][k] == v, f"{fname} field {k}: got {res['conditions'][k]!r}, expected {v!r}"

    # Prefix pattern deduplication on captured value span
    rec_dedup = pm.access(engine, PID, upload=("dedup.docx", _make_docx(["Max FAR <= 3.0"])))
    res_dedup = extract_conditions_from_project_materials(engine, PID, material_ids=[rec_dedup.item.id])
    max_far_provs = [p for p in res_dedup["provenance"] if p["field"] == "max_far"]
    assert len(max_far_provs) == 1
    assert max_far_provs[0]["raw_match"] == "Max FAR <= 3.0"

    # Conflicting min_far > max_far drops both value and min_far provenance rows
    rec_conflict = pm.access(
        engine, PID, upload=("conflict_far.docx", _make_docx(["容积率不大于2.0，容积率不低于2.5。"])),
    )
    res_conflict = extract_conditions_from_project_materials(engine, PID, material_ids=[rec_conflict.item.id])
    assert res_conflict["conditions"]["max_far"] == 2.0
    assert res_conflict["conditions"]["min_far"] is None
    assert not any(p["field"] == "min_far" for p in res_conflict["provenance"])


def test_s4_accepts_locked_supertall_conditions_aligned_with_ledger_bounds(project_env, monkeypatch):
    engine, folder, _ws, _ws_sha = project_env
    store = PlanningConditionsLedgerStore(folder, PID)
    store.lock_conditions(conditions={
        "max_height_m": 350.0,
        "max_far": 25.0,
        "min_setback_m": 80.0,
    })

    variant = {
        "layout_type": "point_towers",
        "orientation_deg": 0.0,
        "setback_m": 6.0,
        "podium_floors": 0,
        "main_floors": 5,
        "stepped_high_floors": 5,
        "floor_height_m": 3.5,
        "coverage_target_pct": 25.0,
        "green_open_ratio_pct": 40.0,
    }
    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
        comp = evaluate_massing_comparison(
            engine,
            PID,
            PARCEL_RECT,
            "plot_super",
            "超高层地块",
            {"max_height_m": 400.0},
            variant,
            variant,
            include_rag=True,
        )
    assert comp["conditions"]["max_height_m"] == 350.0
    assert comp["conditions"]["max_far"] == 25.0
    assert comp["conditions"]["min_setback_m"] == 80.0
    assert "max_height_m" in comp["locked_conditions_meta"]["clamped_fields"]

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-supertall-key")
    with patch("http.client.HTTPSConnection") as https:
        resp = https.return_value.getresponse.return_value
        resp.status = 200
        resp.read.return_value = json.dumps({
            "model": "deepseek-chat",
            "usage": {"prompt_tokens": 100, "completion_tokens": 80, "total_tokens": 180},
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "variant_a": {
                            "layout_type": "courtyard",
                            "orientation_deg": 0,
                            "setback_m": 6.0,
                            "podium_floors": 0,
                            "main_floors": 4,
                            "stepped_high_floors": 5,
                            "floor_height_m": 3.5,
                            "coverage_target_pct": 28.0,
                            "green_open_ratio_pct": 35.0,
                            "program_mix": {"residential_pct": 50, "commercial_pct": 30, "public_service_pct": 20},
                            "rationale": "围合院落组织公共绿院。",
                        },
                        "variant_b": {
                            "layout_type": "point_towers",
                            "orientation_deg": 15,
                            "setback_m": 6.0,
                            "podium_floors": 0,
                            "main_floors": 5,
                            "stepped_high_floors": 6,
                            "floor_height_m": 3.5,
                            "coverage_target_pct": 24.0,
                            "green_open_ratio_pct": 40.0,
                            "program_mix": {"residential_pct": 60, "commercial_pct": 20, "public_service_pct": 20},
                            "rationale": "点式布局打通南北通风廊道。",
                        },
                    }),
                },
            }],
        }).encode("utf-8")
        prop = propose_massing_params_with_deepseek(
            PARCEL_RECT,
            {"max_height_m": 400.0},
            opt_in=True,
            public_data=True,
            folder=folder,
            project_id=PID,
        )
        assert prop["locked_conditions_meta"]["locked_active"] is True
        assert "max_height_m" in prop["locked_conditions_meta"]["clamped_fields"]


def test_readonly_project_dir_never_creates_dirs_and_empty_override_skips_db_creation(project_env):
    engine, folder, _ws, _ws_sha = project_env

    # Invalid or nonexistent project_id MUST NOT trigger mkdir
    assert resolve_project_dir_readonly(engine, "../escape_attempt") is None
    assert resolve_project_dir_readonly(engine, "nonexistent_proj_xyz") is None
    assert not (engine.projects_root / "nonexistent_proj_xyz").exists()
    assert not (engine.projects_root.parent / "escape_attempt").exists()

    with patch("src.engines.rag_engine.retrieve_rag_context", return_value=[]):
        sp2_res = evaluate_rules_and_rag(
            engine,
            "nonexistent_proj_xyz",
            skill_id="massing_study",
            metrics={"far": 2.0},
            planning_conditions={"max_far": 3.0},
        )
    assert sp2_res["locked_conditions_meta"]["locked_active"] is False
    assert not (engine.projects_root / "nonexistent_proj_xyz").exists()

    # Empty override list must NOT create harness-proposals.duckdb, and empty verified_by must fail
    ov_store = ContextBuildingOverrideStore(folder, PID)
    assert ov_store.upsert_overrides([]) == []
    assert not (folder / "harness-proposals.duckdb").exists()

    with pytest.raises(StoreError):
        ov_store.upsert_overrides([
            {"building_id": "bldg_01", "sensitivity": "residential", "verified_by": ""},
        ])
    assert not (folder / "harness-proposals.duckdb").exists()


def test_conditions_ledger_strict_human_ui_sovereignty_403(project_env):
    _engine, folder, _ws, _ws_sha = project_env
    store = PlanningConditionsLedgerStore(folder, PID)
    db_file = folder / "harness-proposals.duckdb"

    for bad_actor in ("agent", "ai", " human_ui ", "HUMAN_UI", "planner_a", "", None, 123):
        with pytest.raises(StoreError) as exc_lock:
            store.lock_conditions(
                conditions={"max_far": 2.0},
                locked_by=bad_actor,  # type: ignore[arg-type]
            )
        assert exc_lock.value.code == "HUMAN_ONLY_CONDITION_LOCK_SOVEREIGNTY"
        assert exc_lock.value.status_code == 403

        with pytest.raises(StoreError) as exc_unlock:
            store.unlock_conditions(
                note="attempt",
                locked_by=bad_actor,  # type: ignore[arg-type]
            )
        assert exc_unlock.value.code == "HUMAN_ONLY_CONDITION_LOCK_SOVEREIGNTY"
        assert exc_unlock.value.status_code == 403

    assert not db_file.exists()

    # Exact "human_ui" succeeds
    lk = store.lock_conditions(conditions={"max_far": 2.0}, locked_by="human_ui")
    assert lk["locked_by"] == "human_ui"
    unlk = store.unlock_conditions(note="human unlock", locked_by="human_ui")
    assert unlk["locked_by"] == "human_ui"


def test_preexisting_stores_strict_c1_readonly_immutability(tmp_path):
    import duckdb
    from desktop.backend.harness_planning import PlanningReceiptStore, RuralVillagePlanStore
    from desktop.backend.harness_s4.engine import MassingStudyStore
    from desktop.backend.harness_sp1.store import _DB_CONFIG, _init_tables

    proj_missing = tmp_path / "missing_db"
    proj_missing.mkdir()
    pid = "proj_c1_ro"
    assert RuralVillagePlanStore(proj_missing, pid).list_plans() == []
    assert PlanningReceiptStore(proj_missing, pid).list_receipts() == []
    assert MassingStudyStore(proj_missing, pid).list_studies() == []
    assert not (proj_missing / "harness-proposals.duckdb").exists()

    # Existing DB containing ONLY SP1 base tables (lacking rural_village_plans, planning_solver_receipts, massing_studies)
    proj_existing = tmp_path / "existing_db"
    proj_existing.mkdir()
    db_path = proj_existing / "harness-proposals.duckdb"
    with duckdb.connect(str(db_path), config=_DB_CONFIG) as db:
        _init_tables(db)
    sha_before = sha256(db_path.read_bytes()).hexdigest()

    assert RuralVillagePlanStore(proj_existing, pid).list_plans() == []
    assert PlanningReceiptStore(proj_existing, pid).list_receipts() == []
    assert MassingStudyStore(proj_existing, pid).list_studies() == []
    assert sha256(db_path.read_bytes()).hexdigest() == sha_before
