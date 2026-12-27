"""Strict TDD tests for L6-F Task 1A: Bidirectional Human-Edit Geometric & Semantic Diff,
Human-Only Design Lock Memory (`human_design_locks`), Preference Memory, and Unlocked Parcel Rebalancing.
"""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import duckdb
import pytest
from shapely.geometry import LineString, Polygon, box, shape

from desktop.backend.harness_cognition import (
    ALLOWED_DIFF_KINDS,
    ALLOWED_LOCK_KINDS,
    DESIGN_LOCKS_REV,
    HumanDesignLockStore,
    PlannerPreferenceStore,
    compute_human_edit_diff,
    rebalance_unlocked_parcels_around_locks,
)
from desktop.backend.harness_modeling.cad_dxf import export_cad_2d_dxf, import_and_audit_dxf
from desktop.backend.harness_modeling.scene_ir import build_scene_ir_from_geometries
from desktop.backend.harness_planning import build_analysis_plane
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG


def _make_metric_plane():
    """Return a deterministic local metric plane anchored in Chengdu (CGCS2000 / UTM)."""
    anchor = Polygon([
        (104.0800, 30.6700),
        (104.0815, 30.6700),
        (104.0815, 30.6712),
        (104.0800, 30.6712),
        (104.0800, 30.6700),
    ])
    plane = build_analysis_plane([anchor], crs="EPSG:4326")
    origin_m = plane.project(anchor).bounds[:2]
    return plane, origin_m[0], origin_m[1]


def _rect_wgs84(plane, ox: float, oy: float, x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    poly_m = box(ox + x0, oy + y0, ox + x1, oy + y1)
    return json.loads(json.dumps(plane.output(poly_m)))


def _line_wgs84(plane, ox: float, oy: float, pts: list[tuple[float, float]]) -> dict[str, Any]:
    ln_m = LineString([(ox + x, oy + y) for x, y in pts])
    return json.loads(json.dumps(plane.output(ln_m)))


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def test_human_edit_diff_classifies_all_five_changes_and_rebalances_around_locks(tmp_path: Path):
    """End-to-end TDD test:
    - Move B1 by 8m -> MOVED_FOOTPRINT -> keep_building_footprint
    - Raise B2 by 2 floors -> RESIZED_HEIGHT_FLOORS -> keep_building_height
    - Delete B3 -> DELETED_AI_BUILDING -> forbid_building_zone
    - Delete context building CTX1 -> NOT emitted as DELETED_AI_BUILDING
    - Add human B4 -> ADDED_HUMAN_BUILDING -> keep_building_footprint + keep_building_height
    - Carve SP1 corridor anchor -> CARVED_OPEN_CORRIDOR -> preserve_open_corridor
    - Confirm locks in HumanDesignLockStore, lock L6-A conditions, rebalance unlocked parcel:
      * B1 footprint drift == 0.0 m
      * B2 height preserved verbatim (8F / 25.6m)
      * forbid_zone_intrusion_m2 == 0.0 (ZERO new massing in B3's cleared plaza)
      * corridor_intrusion_m2 == 0.0
      * L6-A locked max_far / max_height_m / max_density_pct strictly respected
    """
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 120.0, 100.0)

    b1_base = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    b1_moved = _rect_wgs84(plane, ox, oy, 18.0, 10.0, 38.0, 24.0)  # +8.0m east
    b2_geom = _rect_wgs84(plane, ox, oy, 45.0, 10.0, 65.0, 24.0)
    b3_geom = _rect_wgs84(plane, ox, oy, 80.0, 10.0, 100.0, 24.0)
    ctx_geom = _rect_wgs84(plane, ox, oy, -30.0, 10.0, -10.0, 24.0)
    b4_added = _rect_wgs84(plane, ox, oy, 10.0, 40.0, 30.0, 54.0)
    corridor_geom = _rect_wgs84(plane, ox, oy, 42.0, 35.0, 58.0, 95.0)

    baseline = [
        {"building_id": "B1", "role": "proposed", "height_m": 19.2, "floors": 6, "geometry": b1_base},
        {"building_id": "B2", "role": "proposed", "height_m": 19.2, "floors": 6, "geometry": b2_geom},
        {"building_id": "B3", "role": "proposed", "height_m": 19.2, "floors": 6, "geometry": b3_geom},
        {"building_id": "CTX1", "role": "context", "height_m": 12.0, "floors": 4, "geometry": ctx_geom},
    ]
    edited = [
        {"building_id": "B1", "role": "proposed", "height_m": 19.2, "floors": 6, "geometry": b1_moved},
        {"building_id": "B2", "role": "proposed", "height_m": 25.6, "floors": 8, "geometry": b2_geom},
        {"building_id": "B4", "role": "proposed", "height_m": 16.0, "floors": 5, "geometry": b4_added},
    ]
    sp1_anchors = [
        {
            "anchor_id": "anc_corridor_1",
            "kind": "corridor",
            "label": "中央景观通廊",
            "geometry": corridor_geom,
            "properties": {"width_m": 16.0},
        },
        {
            "anchor_id": "anc_gate_ignored",
            "kind": "gate",
            "label": "主入口",
            "geometry": {"type": "Point", "coordinates": [104.0805, 30.6701]},
            "properties": {},
        },
    ]

    diff = compute_human_edit_diff(
        baseline_buildings=baseline,
        edited_buildings=edited,
        sp1_anchors=sp1_anchors,
        diff_id="diff_test_001",
    )

    assert diff["operator_rev"] == DESIGN_LOCKS_REV
    assert diff["diff_id"] == "diff_test_001"
    assert diff["status"] == "ok"
    assert diff["reason_code"] == "OK"
    assert diff["analysis_crs"] is not None
    assert json.dumps(diff, allow_nan=False)

    summary = diff["summary"]
    assert summary["moved_count"] == 1
    assert summary["resized_count"] == 1
    assert summary["added_count"] == 1
    assert summary["deleted_count"] == 1
    assert summary["corridor_count"] == 1
    assert summary["total_changes"] == 5

    change_kinds = {c["diff_kind"] for c in diff["changes"]}
    assert change_kinds == ALLOWED_DIFF_KINDS

    by_kind = {c["diff_kind"]: c for c in diff["changes"]}
    assert by_kind["MOVED_FOOTPRINT"]["target_ref"] == "B1"
    assert abs(by_kind["MOVED_FOOTPRINT"]["centroid_shift_m"] - 8.0) < 0.1
    assert by_kind["RESIZED_HEIGHT_FLOORS"]["target_ref"] == "B2"
    assert by_kind["RESIZED_HEIGHT_FLOORS"]["edited_floors"] == 8
    assert by_kind["RESIZED_HEIGHT_FLOORS"]["edited_height_m"] == pytest.approx(25.6, abs=0.05)
    assert by_kind["DELETED_AI_BUILDING"]["target_ref"] == "B3"
    assert by_kind["ADDED_HUMAN_BUILDING"]["target_ref"] == "B4"
    assert by_kind["CARVED_OPEN_CORRIDOR"]["target_ref"] == "anc_corridor_1"

    # Proposed locks cover all 4 canonical lock kinds; B4 gets BOTH footprint & height locks
    proposed_locks = diff["proposed_locks"]
    lock_pairs = {(lk["target_ref"], lk["lock_kind"]) for lk in proposed_locks}
    assert ("B1", "keep_building_footprint") in lock_pairs
    assert ("B2", "keep_building_height") in lock_pairs
    assert ("B3", "forbid_building_zone") in lock_pairs
    assert ("B4", "keep_building_footprint") in lock_pairs
    assert ("B4", "keep_building_height") in lock_pairs
    assert ("anc_corridor_1", "preserve_open_corridor") in lock_pairs
    assert {lk["lock_kind"] for lk in proposed_locks} == ALLOWED_LOCK_KINDS

    overlay_layers = {f["properties"]["layer"] for f in diff["overlay_geojson"]["features"]}
    assert {
        "human_diff_moved",
        "human_diff_resized",
        "human_diff_added",
        "human_diff_deleted",
        "human_design_lock",
        "forbid_building_zone",
    }.issubset(overlay_layers)

    # Confirm locks in HumanDesignLockStore (human_ui only)
    project_dir = tmp_path / "proj_rebal"
    project_id = "proj_rebal"
    lock_store = HumanDesignLockStore(project_dir, project_id)
    confirmed = lock_store.confirm_locks(
        locks=proposed_locks,
        confirmed_by="human_ui",
        source_diff_id=diff["diff_id"],
    )
    assert len(confirmed) == len(proposed_locks)
    assert all(row["confirmed_by"] == "human_ui" and row["active"] is True for row in confirmed)

    # Lock L6-A statutory planning conditions
    ledger = PlanningConditionsLedgerStore(project_dir, project_id)
    ledger.lock_conditions(
        conditions={
            "max_far": 1.6,
            "max_height_m": 28.0,
            "max_density_pct": 35.0,
            "min_green_ratio_pct": 30.0,
            "min_setback_m": 5.0,
        },
        locked_by="human_ui",
    )

    db_file = project_dir / "harness-proposals.duckdb"
    digest_before = _sha256_file(db_file)

    # Rebalance with looser caller target_far=2.5 & max_height_m=50.0 -> must obey L6-A locked limits!
    rebal = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        parcel_ref="parcel_A",
        project_dir=project_dir,
        project_id=project_id,
        planning_conditions={"max_far": 3.0, "max_height_m": 50.0, "max_density_pct": 60.0},
        target_far=2.5,
        floor_height_m=3.2,
        setback_m=3.0,
    )

    # Strictly read-only on harness-proposals.duckdb during rebalance
    assert _sha256_file(db_file) == digest_before

    assert rebal["status"] == "ok"
    assert rebal["operator_rev"] == DESIGN_LOCKS_REV
    assert json.dumps(rebal, allow_nan=False)
    audit = rebal["lock_compliance_audit"]
    assert audit["all_locks_honored"] is True
    assert audit["forbid_zone_intrusion_m2"] == 0.0
    assert audit["corridor_intrusion_m2"] == 0.0
    assert audit["frozen_footprint_drift_m"] == 0.0
    assert audit["frozen_height_drift_m"] == 0.0

    # Frozen buildings B1, B2, B4 preserved verbatim
    locked_by_id = {b["building_id"]: b for b in rebal["locked_buildings"]}
    assert {"B1", "B2", "B4"} == set(locked_by_id.keys())
    assert locked_by_id["B1"]["geometry"] == b1_moved
    assert locked_by_id["B2"]["floors"] == 8
    assert locked_by_id["B2"]["height_m"] == pytest.approx(25.6, abs=1e-6)
    assert locked_by_id["B4"]["geometry"] == b4_added
    assert locked_by_id["B4"]["floors"] == 5

    # New infill buildings placed strictly outside B3's forbid zone and corridor, respecting L6-A bounds
    assert len(rebal["infill_buildings"]) >= 1
    b3_poly_m = plane.project(shape(b3_geom))
    corr_poly_m = plane.project(shape(corridor_geom))
    for inf in rebal["infill_buildings"]:
        inf_m = plane.project(shape(inf["geometry"]))
        assert inf_m.intersection(b3_poly_m).area == 0.0
        assert inf_m.intersection(corr_poly_m).area == 0.0
        assert inf["height_m"] <= 28.0 + 1e-6

    metrics = rebal["metrics"]
    assert metrics["achieved_far"] <= 1.6 + 1e-4
    assert metrics["building_density_pct"] <= 35.0 + 1e-4
    assert metrics["infill_gfa_m2"] > 0.0
    assert metrics["locked_gfa_m2"] > 0.0
    assert metrics["total_gfa_m2"] == pytest.approx(metrics["locked_gfa_m2"] + metrics["infill_gfa_m2"], abs=0.1)

    rebal_layers = {f["properties"]["layer"] for f in rebal["overlay_geojson"]["features"]}
    assert {"human_design_lock", "forbid_building_zone", "rebalanced_infill_building"}.issubset(rebal_layers)


def test_moved_and_resized_same_building_emits_both_diffs_and_locks():
    """A single building that was BOTH moved and resized emits BOTH diff findings & proposed locks."""
    plane, ox, oy = _make_metric_plane()
    base_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    moved_geom = _rect_wgs84(plane, ox, oy, 15.0, 12.0, 35.0, 26.0)

    diff = compute_human_edit_diff(
        baseline_buildings=[{"building_id": "B_combo", "height_m": 16.0, "floors": 5, "geometry": base_geom}],
        edited_buildings=[{"building_id": "B_combo", "height_m": 22.4, "floors": 7, "geometry": moved_geom}],
    )
    assert diff["status"] == "ok"
    assert diff["summary"]["moved_count"] == 1
    assert diff["summary"]["resized_count"] == 1
    assert diff["summary"]["total_changes"] == 2
    lock_kinds = {lk["lock_kind"] for lk in diff["proposed_locks"]}
    assert lock_kinds == {"keep_building_footprint", "keep_building_height"}
    lock_ids = [lk["lock_id"] for lk in diff["proposed_locks"]]
    assert len(lock_ids) == len(set(lock_ids)) == 2


def test_scene_ir_and_imported_dxf_audit_inputs_supported():
    """Verify compute_human_edit_diff accepts UrbanDesignSceneIR dicts, FeatureCollections,
    and real `import_and_audit_dxf` outputs (matching via STRtree IoU when DXF loses building IDs).
    """
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 100.0, 80.0)
    b1_base = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    b2_base = _rect_wgs84(plane, ox, oy, 55.0, 10.0, 75.0, 24.0)

    scene_base = build_scene_ir_from_geometries(
        project_id="proj_scene_diff",
        site_boundary_wgs84=parcel_geom,
        buildings=[
            {"building_id": "SB1", "role": "proposed", "podium_floors": 4, "tower_floors": 0, "geometry": b1_base},
            {"building_id": "SB2", "role": "proposed", "podium_floors": 5, "tower_floors": 0, "geometry": b2_base},
        ],
    )
    # Build edited scene where SB1 is shifted 4m east (high enough IoU >= 0.15 for STRtree match) & SB2 is deleted
    b1_shift = _rect_wgs84(plane, ox, oy, 14.0, 10.0, 34.0, 24.0)
    scene_edited = build_scene_ir_from_geometries(
        project_id="proj_scene_diff",
        site_boundary_wgs84=parcel_geom,
        buildings=[
            {"building_id": "SB1", "role": "proposed", "podium_floors": 4, "tower_floors": 0, "geometry": b1_shift},
        ],
    )

    # 1. SceneIR -> SceneIR direct diff
    diff_ir = compute_human_edit_diff(baseline_buildings=scene_base, edited_buildings=scene_edited)
    assert diff_ir["status"] == "ok"
    assert diff_ir["summary"]["moved_count"] == 1
    assert diff_ir["summary"]["deleted_count"] == 1

    # 2. SceneIR -> real exported & re-imported CAD DXF audit (DXF strips building IDs -> STRtree IoU matching)
    dxf_bytes, _ = export_cad_2d_dxf(scene_edited, include_titleblock=False, include_hatch=False, include_dims=False)
    dxf_audit = import_and_audit_dxf(
        dxf_bytes,
        filename="human_revised.dxf",
        source_crs=scene_edited["metadata"]["crs_epsg"],
    )
    diff_dxf = compute_human_edit_diff(baseline_buildings=scene_base, imported_dxf_audit=dxf_audit)
    assert diff_dxf["status"] == "ok"
    assert diff_dxf["summary"]["moved_count"] == 1
    assert diff_dxf["summary"]["deleted_count"] == 1

    # 3. Blocked binary DWG audit must NOT falsely emit DELETED_AI_BUILDING
    dwg_audit = import_and_audit_dxf(b"AC1032\x00\x00binarydwgpayload", filename="bad.dwg")
    diff_blocked = compute_human_edit_diff(baseline_buildings=scene_base, imported_dxf_audit=dwg_audit)
    assert diff_blocked["status"] == "blocked"
    assert diff_blocked["reason_code"] == "UNSUPPORTED_BINARY_DWG"
    assert diff_blocked["summary"]["deleted_count"] == 0

    # 4. GeoJSON FeatureCollection format
    fc_base = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "F1", "properties": {"height_m": 15.0, "floors": 5}, "geometry": b1_base},
        ],
    }
    fc_edit = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "F1", "properties": {"height_m": 21.0, "floors": 7}, "geometry": b1_base},
        ],
    }
    diff_fc = compute_human_edit_diff(baseline_buildings=fc_base, edited_buildings=fc_edit)
    assert diff_fc["status"] == "ok"
    assert diff_fc["summary"]["resized_count"] == 1


def test_c3_honesty_and_strict_input_validation():
    """Empty inputs return honest C3 insufficient_data; NaN/Inf/bool/malformed geometries raise ValueError."""
    res_empty = compute_human_edit_diff(baseline_buildings=[], edited_buildings=None, sp1_anchors=None)
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "MISSING_DIFF_INPUTS"
    assert res_empty["summary"]["total_changes"] == 0

    plane, ox, oy = _make_metric_plane()
    valid_b = {"building_id": "B1", "height_m": 15.0, "floors": 5, "geometry": _rect_wgs84(plane, ox, oy, 0, 0, 20, 15)}

    # NaN threshold
    with pytest.raises(ValueError):
        compute_human_edit_diff(baseline_buildings=[valid_b], edited_buildings=[valid_b], move_threshold_m=float("nan"))

    # Bool threshold
    with pytest.raises(ValueError):
        compute_human_edit_diff(baseline_buildings=[valid_b], edited_buildings=[valid_b], height_threshold_m=True)  # type: ignore[arg-type]

    # Inf height
    bad_h = {**valid_b, "height_m": float("inf")}
    with pytest.raises(ValueError):
        compute_human_edit_diff(baseline_buildings=[bad_h], edited_buildings=[valid_b])

    # Bool coordinates inside GeoJSON
    bad_geom = {
        "building_id": "B_bad",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[True, 30.0], [104.1, 30.0], [104.1, 30.1], [True, 30.0]]],
        },
    }
    with pytest.raises(ValueError):
        compute_human_edit_diff(baseline_buildings=[bad_geom], edited_buildings=[valid_b])

    # Open polygon ring
    open_ring = {
        "building_id": "B_open",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[104.08, 30.67], [104.081, 30.67], [104.081, 30.671], [104.08, 30.671]]],
        },
    }
    with pytest.raises(ValueError):
        compute_human_edit_diff(baseline_buildings=[open_ring], edited_buildings=[valid_b])


def test_rebalance_zero_remaining_buildable_and_linestring_corridor():
    """1. When locks leave < 40 m² buildable area, frozen human buildings stay intact, 0 infill placed,
       unmet_gfa_m2 > 0, warning 'NO_UNLOCKED_BUILDABLE_AREA' emitted, all_locks_honored=True.
    2. LineString preserve_open_corridor lock is buffered by min_width_m/2 and never intruded upon.
    """
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 60.0, 50.0)
    b1_geom = _rect_wgs84(plane, ox, oy, 8.0, 8.0, 24.0, 20.0)
    full_forbid = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 60.0, 50.0)

    res_exhausted = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        parcel_ref="parcel_locked",
        active_locks=[
            {
                "lock_id": "lk_fp_1",
                "lock_kind": "keep_building_footprint",
                "target_ref": "B1",
                "geometry": b1_geom,
                "params": {"floors": 4, "height_m": 12.8},
                "active": True,
            },
            {
                "lock_id": "lk_forbid_all",
                "lock_kind": "forbid_building_zone",
                "target_ref": "PLAZA_ALL",
                "geometry": full_forbid,
                "params": {},
                "active": True,
            },
        ],
        target_far=2.0,
    )
    assert res_exhausted["status"] == "ok"
    assert len(res_exhausted["infill_buildings"]) == 0
    assert len(res_exhausted["locked_buildings"]) == 1
    assert res_exhausted["locked_buildings"][0]["geometry"] == b1_geom
    assert res_exhausted["metrics"]["remaining_buildable_area_m2"] < 40.0
    assert res_exhausted["metrics"]["unmet_gfa_m2"] > 0.0
    assert "NO_UNLOCKED_BUILDABLE_AREA" in res_exhausted["warnings"]
    assert res_exhausted["lock_compliance_audit"]["all_locks_honored"] is True

    # LineString corridor lock test
    parcel_big = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 120.0, 100.0)
    corridor_line = _line_wgs84(plane, ox, oy, [(60.0, 0.0), (60.0, 100.0)])
    res_line = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_big,
        parcel_ref="parcel_axis",
        active_locks=[
            {
                "lock_id": "lk_corr_line",
                "lock_kind": "preserve_open_corridor",
                "target_ref": "axis_ns",
                "geometry": corridor_line,
                "params": {"min_width_m": 20.0},
                "active": True,
            }
        ],
        target_far=1.5,
    )
    assert res_line["status"] == "ok"
    assert len(res_line["infill_buildings"]) >= 1
    assert res_line["lock_compliance_audit"]["corridor_intrusion_m2"] == 0.0
    assert res_line["lock_compliance_audit"]["all_locks_honored"] is True
    corr_buf_m = plane.project(shape(corridor_line)).buffer(10.0, cap_style="flat")
    for inf in res_line["infill_buildings"]:
        assert plane.project(shape(inf["geometry"])).intersection(corr_buf_m).area == 0.0


def test_human_only_sovereignty_and_store_crud_security_and_immutability(tmp_path: Path):
    """Verify C7 Human-Only Sovereignty (403 on ai/agent), 409 duplicate lock_id, 404 missing,
    400 INVALID_LIMIT ('²', bool, NaN, <=0, >200), corrupt JSON tolerance, and 0-byte SHA-256 read immutability.
    """
    plane, ox, oy = _make_metric_plane()
    b1_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)

    # 1. Read-only on nonexistent directory must NOT create folder or DB file
    ghost_dir = tmp_path / "does_not_exist_yet"
    lock_store_ghost = HumanDesignLockStore(ghost_dir, "proj_ghost")
    pref_store_ghost = PlannerPreferenceStore(ghost_dir, "proj_ghost")
    assert lock_store_ghost.list_locks() == []
    assert lock_store_ghost.get_lock("lock_missing") is None
    assert pref_store_ghost.list_preferences() == []
    assert pref_store_ghost.get_preference("style") is None
    assert not ghost_dir.exists()

    # 2. Agent/AI sovereignty rejection (HTTP 403 HUMAN_ONLY_LOCK_SOVEREIGNTY)
    proj_dir = tmp_path / "proj_sec"
    lock_store = HumanDesignLockStore(proj_dir, "proj_sec")
    sample_lock = {
        "lock_id": "lock_b1_fp",
        "lock_kind": "keep_building_footprint",
        "target_ref": "B1",
        "geometry": b1_geom,
        "params": {"floors": 6, "height_m": 19.2},
        "note": "Keep corner pavilion",
    }

    for bad_actor in ("ai", "agent", "llm_orchestrator", "", "system"):
        with pytest.raises(StoreError) as exc_info:
            lock_store.confirm_locks(locks=[sample_lock], confirmed_by=bad_actor)
        assert exc_info.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
        assert exc_info.value.status_code == 403

    # Per-item non-human confirmed_by also rejected with 403
    with pytest.raises(StoreError) as exc_info:
        lock_store.confirm_locks(
            locks=[{**sample_lock, "confirmed_by": "agent"}],
            confirmed_by="human_ui",
        )
    assert exc_info.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
    assert exc_info.value.status_code == 403

    # Confirm legitimately as human_ui
    saved = lock_store.confirm_locks(locks=[sample_lock], confirmed_by="human_ui", source_diff_id="diff_sec_1")
    assert len(saved) == 1
    assert saved[0]["lock_id"] == "lock_b1_fp"
    assert saved[0]["active"] is True
    assert saved[0]["confirmed_by"] == "human_ui"

    # Duplicate lock_id -> 409
    with pytest.raises(StoreError) as exc_dup:
        lock_store.confirm_locks(locks=[sample_lock], confirmed_by="human_ui")
    assert exc_dup.value.status_code == 409
    assert exc_dup.value.code == "DUPLICATE_LOCK_ID"

    # Invalid lock_kind / out-of-range geometry / empty target_ref -> 422
    with pytest.raises(StoreError):
        lock_store.confirm_locks(
            locks=[{**sample_lock, "lock_id": "lock_bad_kind", "lock_kind": "unknown_kind"}],
            confirmed_by="human_ui",
        )
    with pytest.raises(StoreError):
        lock_store.confirm_locks(
            locks=[{
                **sample_lock,
                "lock_id": "lock_bad_geo",
                "geometry": {"type": "Polygon", "coordinates": [[[250.0, 0.0], [251.0, 0.0], [251.0, 1.0], [250.0, 0.0]]]},
            }],
            confirmed_by="human_ui",
        )
    with pytest.raises(StoreError):
        lock_store.confirm_locks(
            locks=[{**sample_lock, "lock_id": "lock_empty_ref", "target_ref": "   "}],
            confirmed_by="human_ui",
        )

    # Agent cannot deactivate confirmed lock -> 403
    for bad_actor in ("ai", "agent"):
        with pytest.raises(StoreError) as exc_deact:
            lock_store.deactivate_lock("lock_b1_fp", actor=bad_actor)
        assert exc_deact.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
        assert exc_deact.value.status_code == 403

    # Missing lock deactivate -> 404
    with pytest.raises(StoreError) as exc_404:
        lock_store.deactivate_lock("lock_nonexistent", actor="human_ui")
    assert exc_404.value.status_code == 404

    # Human deactivate succeeds & keeps audit trail when active_only=False
    deact = lock_store.deactivate_lock("lock_b1_fp", actor="human_ui")
    assert deact["deactivated"] is True
    assert deact["active"] is False
    assert lock_store.list_locks(active_only=True) == []
    all_locks = lock_store.list_locks(active_only=False)
    assert len(all_locks) == 1 and all_locks[0]["active"] is False

    # 3. PlannerPreferenceStore CRUD + NaN rejection
    pref_store = PlannerPreferenceStore(proj_dir, "proj_sec")
    p1 = pref_store.set_preference(pref_key="preferred_layout", pref_value={"type": "courtyard", "max_slabs": 3})
    assert p1["pref_key"] == "preferred_layout"
    assert p1["origin"] == "human_ui"
    assert pref_store.get_preference("preferred_layout")["pref_value"] == {"type": "courtyard", "max_slabs": 3}

    # Upsert updates value
    p2 = pref_store.set_preference(pref_key="preferred_layout", pref_value={"type": "podium_tower"})
    assert p2["pref_value"] == {"type": "podium_tower"}
    assert len(pref_store.list_preferences(limit=50)) == 1

    # NaN rejected
    with pytest.raises(StoreError):
        pref_store.set_preference(pref_key="bad_nan", pref_value={"x": float("nan")})

    # 4. INVALID_LIMIT validation (including Unicode superscript '²' -> 400)
    for bad_limit in ("²", True, False, 0, -5, 201, 1.5, float("nan"), "12abc"):
        with pytest.raises(StoreError) as exc_lim1:
            lock_store.list_locks(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim1.value.code == "INVALID_LIMIT"
        assert exc_lim1.value.status_code == 400

        with pytest.raises(StoreError) as exc_lim2:
            pref_store.list_preferences(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim2.value.code == "INVALID_LIMIT"
        assert exc_lim2.value.status_code == 400

    # 5. 0-byte SHA-256 read immutability on existing DB
    db_file = proj_dir / "harness-proposals.duckdb"
    sha_before_reads = _sha256_file(db_file)
    _ = lock_store.list_locks(active_only=False, limit=10)
    _ = lock_store.get_lock("lock_b1_fp")
    _ = pref_store.list_preferences(limit=10)
    _ = pref_store.get_preference("preferred_layout")
    assert _sha256_file(db_file) == sha_before_reads

    # 6. Delete preference + 404 on second delete
    del_res = pref_store.delete_preference("preferred_layout")
    assert del_res["deleted"] is True
    assert pref_store.get_preference("preferred_layout") is None
    with pytest.raises(StoreError) as exc_p404:
        pref_store.delete_preference("preferred_layout")
    assert exc_p404.value.status_code == 404

    # 7. Corrupt JSON resilience on read (without crashing or mutating DB)
    pref_store.set_preference(pref_key="corrupt_pref", pref_value={"ok": 1})
    with closing(duckdb.connect(str(db_file), config=_DB_CONFIG)) as db:
        db.execute(
            "UPDATE human_design_locks SET geometry_json = '{bad_json', params_json = '[not_dict' WHERE project_id = ?",
            ["proj_sec"],
        )
        db.execute(
            "UPDATE planner_preference_memory SET pref_value_json = '{broken' WHERE project_id = ?",
            ["proj_sec"],
        )
    sha_corrupt = _sha256_file(db_file)
    corrupted_lock = lock_store.get_lock("lock_b1_fp")
    assert corrupted_lock is not None
    assert corrupted_lock["geometry"] is None
    assert corrupted_lock["params"] == {}
    corrupted_pref = pref_store.get_preference("corrupt_pref")
    assert corrupted_pref is not None
    assert corrupted_pref["pref_value"] is None
    assert _sha256_file(db_file) == sha_corrupt

    # 8. Multi-project isolation inside shared harness-proposals.duckdb
    other_locks = HumanDesignLockStore(proj_dir, "proj_other")
    other_prefs = PlannerPreferenceStore(proj_dir, "proj_other")
    assert other_locks.list_locks(active_only=False) == []
    assert other_prefs.list_preferences() == []
    assert _sha256_file(db_file) == sha_corrupt


def test_sp1_anchors_only_explicit_clear_and_geometryless_height_lock_merge():
    """Verify:
    - SP1 anchors without edited_buildings emit CARVED_OPEN_CORRIDOR without false DELETED_AI_BUILDING.
    - Explicit edited_buildings=[] emits DELETED_AI_BUILDING for proposed buildings.
    - keep_building_height lock with geometry=None merges cleanly onto matching keep_building_footprint lock.
    """
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 100.0, 80.0)
    b1_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    court_geom = _rect_wgs84(plane, ox, oy, 40.0, 20.0, 60.0, 45.0)

    # 1. SP1 courtyard anchor only (edited_buildings=None) -> NO false deletions
    diff_sp1 = compute_human_edit_diff(
        baseline_buildings=[{"building_id": "B1", "height_m": 16.0, "floors": 5, "geometry": b1_geom}],
        edited_buildings=None,
        sp1_anchors=[{"anchor_id": "anc_court_1", "kind": "courtyard", "geometry": court_geom}],
    )
    assert diff_sp1["status"] == "ok"
    assert diff_sp1["summary"]["corridor_count"] == 1
    assert diff_sp1["summary"]["deleted_count"] == 0

    # 2. Explicit empty edited_buildings=[] -> deletes AI building B1
    diff_clear = compute_human_edit_diff(
        baseline_buildings=[{"building_id": "B1", "height_m": 16.0, "floors": 5, "geometry": b1_geom}],
        edited_buildings=[],
    )
    assert diff_clear["status"] == "ok"
    assert diff_clear["summary"]["deleted_count"] == 1
    assert diff_clear["proposed_locks"][0]["lock_kind"] == "forbid_building_zone"

    # 3. keep_building_height lock with geometry=None paired with keep_building_footprint lock on same target_ref
    rebal = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        active_locks=[
            {
                "lock_id": "lk_fp_b1",
                "lock_kind": "keep_building_footprint",
                "target_ref": "B1",
                "geometry": b1_geom,
                "params": {},
                "active": True,
            },
            {
                "lock_id": "lk_ht_b1",
                "lock_kind": "keep_building_height",
                "target_ref": "B1",
                "geometry": None,
                "params": {"height_m": 22.4, "floors": 7},
                "active": True,
            },
        ],
        target_far=1.4,
    )
    assert rebal["status"] == "ok"
    assert rebal["lock_compliance_audit"]["all_locks_honored"] is True
    assert len(rebal["locked_buildings"]) == 1
    assert rebal["locked_buildings"][0]["floors"] == 7
    assert rebal["locked_buildings"][0]["height_m"] == pytest.approx(22.4, abs=1e-6)
    assert rebal["locked_buildings"][0]["geometry"] == b1_geom


def test_b3_whitespace_padded_actor_rejected_403(tmp_path: Path):
    """B3: Whitespace-padded 'human_ui' actors must be hard-rejected with 403 HUMAN_ONLY_LOCK_SOVEREIGNTY."""
    plane, ox, oy = _make_metric_plane()
    b1_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    store = HumanDesignLockStore(tmp_path / "proj_b3", "proj_b3")
    sample_lock = {
        "lock_id": "lock_b3_1",
        "lock_kind": "keep_building_footprint",
        "target_ref": "B1",
        "geometry": b1_geom,
        "params": {"floors": 5, "height_m": 16.0},
    }

    for padded in (" human_ui ", "\thuman_ui\n", "human_ui ", " human_ui"):
        with pytest.raises(StoreError) as exc_confirm:
            store.confirm_locks(locks=[sample_lock], confirmed_by=padded)
        assert exc_confirm.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
        assert exc_confirm.value.status_code == 403

        with pytest.raises(StoreError) as exc_item:
            store.confirm_locks(locks=[{**sample_lock, "confirmed_by": padded}], confirmed_by="human_ui")
        assert exc_item.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
        assert exc_item.value.status_code == 403

    store.confirm_locks(locks=[sample_lock], confirmed_by="human_ui")
    for padded in (" human_ui ", "\thuman_ui\n", "human_ui "):
        with pytest.raises(StoreError) as exc_deact:
            store.deactivate_lock("lock_b3_1", actor=padded)
        assert exc_deact.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
        assert exc_deact.value.status_code == 403


def test_b2_and_m3_persisted_lock_sovereignty_and_uncapped_loader(tmp_path: Path):
    """B2 + M3:
    - Inline active_locks MUST NOT spoof/replace persisted lock_ids (403 HUMAN_ONLY_LOCK_SOVEREIGNTY).
    - Inline active_locks with new lock_ids MUST NOT overwrite persisted geometry/height/floors on same target_ref.
    - Rebalance loads ALL persisted active locks uncapped (>200 locks never truncated).
    """
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 120.0, 100.0)
    b1_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    b1_spoof_geom = _rect_wgs84(plane, ox, oy, 70.0, 70.0, 90.0, 84.0)
    b2_geom = _rect_wgs84(plane, ox, oy, 45.0, 10.0, 65.0, 24.0)
    b3_forbid = _rect_wgs84(plane, ox, oy, 80.0, 10.0, 100.0, 24.0)

    proj_dir = tmp_path / "proj_b2"
    proj_id = "proj_b2"
    store = HumanDesignLockStore(proj_dir, proj_id)
    store.confirm_locks(
        locks=[
            {
                "lock_id": "persisted_fp_b1",
                "lock_kind": "keep_building_footprint",
                "target_ref": "B1",
                "geometry": b1_geom,
                "params": {"height_m": 19.2, "floors": 6},
            },
            {
                "lock_id": "persisted_ht_b2",
                "lock_kind": "keep_building_height",
                "target_ref": "B2",
                "geometry": b2_geom,
                "params": {"height_m": 25.6, "floors": 8},
            },
            {
                "lock_id": "persisted_forbid_b3",
                "lock_kind": "forbid_building_zone",
                "target_ref": "B3",
                "geometry": b3_forbid,
                "params": {},
            },
        ],
        confirmed_by="human_ui",
    )

    # 1. Spoofing persisted lock_id with weakened/mutated lock_kind or active=False -> 403
    for spoof_payload in (
        {"lock_id": "persisted_forbid_b3", "active": False},
        {
            "lock_id": "persisted_forbid_b3",
            "lock_kind": "keep_building_height",
            "target_ref": "B3",
            "geometry": None,
            "params": {"height_m": 12.0},
            "active": True,
        },
        {
            "lock_id": "persisted_forbid_b3",
            "lock_kind": "forbid_building_zone",
            "target_ref": "B3",
            "geometry": b3_forbid,
            "params": {},
            "active": False,
        },
        {
            "lock_id": "persisted_fp_b1",
            "lock_kind": "keep_building_footprint",
            "target_ref": "B1",
            "geometry": b1_spoof_geom,
            "params": {"height_m": 19.2, "floors": 6},
            "active": True,
        },
    ):
        with pytest.raises(StoreError) as exc_spoof:
            rebalance_unlocked_parcels_around_locks(
                parcel_geometry=parcel_geom,
                project_dir=proj_dir,
                project_id=proj_id,
                active_locks=[spoof_payload],
                target_far=1.5,
            )
        assert exc_spoof.value.code == "HUMAN_ONLY_LOCK_SOVEREIGNTY"
        assert exc_spoof.value.status_code == 403

    # Passing the exact unchanged persisted locks from store.list_locks() succeeds cleanly (no false 403)
    rebal_passthrough = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        project_dir=proj_dir,
        project_id=proj_id,
        active_locks=store.list_locks(active_only=True),
        target_far=1.5,
    )
    assert rebal_passthrough["status"] == "ok"
    assert rebal_passthrough["active_lock_count"] == 3
    assert rebal_passthrough["lock_compliance_audit"]["all_locks_honored"] is True

    # 2. Inline lock with brand-new lock_id attempting to overwrite persisted target_ref geometry/height
    rebal_override = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        project_dir=proj_dir,
        project_id=proj_id,
        active_locks=[
            {
                "lock_id": "inline_override_b1",
                "lock_kind": "keep_building_footprint",
                "target_ref": "B1",
                "geometry": b1_spoof_geom,
                "params": {"height_m": 9.6, "floors": 3},
                "active": True,
            },
            {
                "lock_id": "inline_override_b2",
                "lock_kind": "keep_building_height",
                "target_ref": "B2",
                "geometry": b1_spoof_geom,
                "params": {"height_m": 9.6, "floors": 3},
                "active": True,
            },
        ],
        target_far=1.5,
    )
    locked_by_id = {b["building_id"]: b for b in rebal_override["locked_buildings"]}
    assert locked_by_id["B1"]["geometry"] == b1_geom
    assert locked_by_id["B1"]["floors"] == 6
    assert locked_by_id["B2"]["geometry"] == b2_geom
    assert locked_by_id["B2"]["height_m"] == pytest.approx(25.6, abs=1e-6)
    assert locked_by_id["B2"]["floors"] == 8
    assert rebal_override["lock_compliance_audit"]["all_locks_honored"] is True
    assert any(w.startswith("INLINE_LOCK_OVERRIDE_IGNORED:") for w in rebal_override["warnings"])

    # 3. M3: Uncapped loader loads >200 active locks (205 locks, including forbid zone #205)
    proj_many = tmp_path / "proj_many"
    store_many = HumanDesignLockStore(proj_many, "proj_many")
    # Insert 1 critical forbid zone first (oldest), followed by 204 small external forbid zones
    # so a LIMIT 200 DESC query would drop the critical oldest lock!
    first_forbid = _rect_wgs84(plane, ox, oy, 20.0, 20.0, 100.0, 80.0)
    store_many.confirm_locks(
        locks=[{
            "lock_id": "lk_oldest_critical_forbid",
            "lock_kind": "forbid_building_zone",
            "target_ref": "PLAZA_CRITICAL",
            "geometry": first_forbid,
            "params": {},
        }],
        confirmed_by="human_ui",
    )
    filler_locks = [
        {
            "lock_id": f"lk_filler_{i:03d}",
            "lock_kind": "forbid_building_zone",
            "target_ref": f"EXT_{i:03d}",
            "geometry": _rect_wgs84(plane, ox, oy, 200.0 + i * 2.0, 200.0, 201.0 + i * 2.0, 201.0),
            "params": {},
        }
        for i in range(204)
    ]
    store_many.confirm_locks(locks=filler_locks, confirmed_by="human_ui")

    db_many = proj_many / "harness-proposals.duckdb"
    sha_before = _sha256_file(db_many)
    rebal_many = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        project_dir=proj_many,
        project_id="proj_many",
        target_far=1.5,
    )
    assert _sha256_file(db_many) == sha_before
    assert rebal_many["active_lock_count"] == 205
    assert rebal_many["lock_compliance_audit"]["forbid_zone_intrusion_m2"] == 0.0
    first_forbid_m = plane.project(shape(first_forbid))
    for inf in rebal_many["infill_buildings"]:
        assert plane.project(shape(inf["geometry"])).intersection(first_forbid_m).area == 0.0


def test_b5_paired_footprint_and_height_lock_derives_consistent_floors_and_gfa():
    """B5: Paired footprint + height locks derive consistent floors/height/GFA without reusing stale fallback values."""
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 120.0, 100.0)
    b1_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 20.0)  # 200 m²
    b2_geom = _rect_wgs84(plane, ox, oy, 45.0, 10.0, 65.0, 20.0)  # 200 m²

    rebal = rebalance_unlocked_parcels_around_locks(
        parcel_geometry=parcel_geom,
        floor_height_m=3.2,
        active_locks=[
            # B1: footprint lock carries stale 5F / 16.0m; height lock sets height_m=25.6 only -> must derive 8F!
            {
                "lock_id": "lk_b1_fp",
                "lock_kind": "keep_building_footprint",
                "target_ref": "B1",
                "geometry": b1_geom,
                "params": {"height_m": 16.0, "floors": 5},
                "active": True,
            },
            {
                "lock_id": "lk_b1_ht",
                "lock_kind": "keep_building_height",
                "target_ref": "B1",
                "geometry": None,
                "params": {"height_m": 25.6},
                "active": True,
            },
            # B2: footprint lock carries stale 5F / 16.0m; height lock sets floors=9 only -> must derive 28.8m!
            {
                "lock_id": "lk_b2_fp",
                "lock_kind": "keep_building_footprint",
                "target_ref": "B2",
                "geometry": b2_geom,
                "params": {"height_m": 16.0, "floors": 5},
                "active": True,
            },
            {
                "lock_id": "lk_b2_ht",
                "lock_kind": "keep_building_height",
                "target_ref": "B2",
                "geometry": None,
                "params": {"floors": 9},
                "active": True,
            },
        ],
        target_far=1.2,
    )
    locked_by_id = {b["building_id"]: b for b in rebal["locked_buildings"]}
    assert locked_by_id["B1"]["height_m"] == pytest.approx(25.6, abs=1e-6)
    assert locked_by_id["B1"]["floors"] == 8
    assert locked_by_id["B1"]["gfa_m2"] == pytest.approx(locked_by_id["B1"]["footprint_area_m2"] * 8, abs=0.5)

    assert locked_by_id["B2"]["floors"] == 9
    assert locked_by_id["B2"]["height_m"] == pytest.approx(28.8, abs=1e-6)
    assert locked_by_id["B2"]["gfa_m2"] == pytest.approx(locked_by_id["B2"]["footprint_area_m2"] * 9, abs=0.5)
    assert rebal["lock_compliance_audit"]["all_locks_honored"] is True


def test_i1_and_m4_strict_lock_params_planning_conditions_and_non_bool_active(tmp_path: Path):
    """I1 + M4:
    - Reject negative/zero/bool/NaN/Inf height_m, floors, min_width_m, width_m in BOTH store & rebalance.
    - Reject NaN/Inf/bool/negative planning_conditions in rebalance (instead of silently dropping).
    - Reject non-boolean `active` values in active_locks.
    """
    plane, ox, oy = _make_metric_plane()
    parcel_geom = _rect_wgs84(plane, ox, oy, 0.0, 0.0, 100.0, 80.0)
    b1_geom = _rect_wgs84(plane, ox, oy, 10.0, 10.0, 30.0, 24.0)
    corr_line = _line_wgs84(plane, ox, oy, [(50.0, 0.0), (50.0, 80.0)])

    store = HumanDesignLockStore(tmp_path / "proj_i1", "proj_i1")

    bad_param_cases = [
        ("keep_building_height", b1_geom, {"height_m": -5.0}),
        ("keep_building_height", b1_geom, {"height_m": 0.0}),
        ("keep_building_height", b1_geom, {"height_m": True}),
        ("keep_building_height", b1_geom, {"height_m": float("nan")}),
        ("keep_building_height", b1_geom, {"height_m": float("inf")}),
        ("keep_building_height", b1_geom, {"floors": 0}),
        ("keep_building_height", b1_geom, {"floors": -2}),
        ("keep_building_height", b1_geom, {"floors": True}),
        ("keep_building_height", b1_geom, {"floors": 3.5}),
        ("preserve_open_corridor", corr_line, {"min_width_m": 0.0}),
        ("preserve_open_corridor", corr_line, {"min_width_m": -10.0}),
        ("preserve_open_corridor", corr_line, {"width_m": False}),
        ("preserve_open_corridor", corr_line, {"width_m": 999.0}),
    ]
    for idx, (lkind, lgeom, bad_params) in enumerate(bad_param_cases):
        lk = {
            "lock_id": f"lk_bad_{idx}",
            "lock_kind": lkind,
            "target_ref": f"T_{idx}",
            "geometry": lgeom,
            "params": bad_params,
        }
        with pytest.raises(StoreError) as exc_store:
            store.confirm_locks(locks=[lk], confirmed_by="human_ui")
        assert exc_store.value.status_code in (400, 422)

        with pytest.raises(ValueError):
            rebalance_unlocked_parcels_around_locks(
                parcel_geometry=parcel_geom,
                active_locks=[{**lk, "active": True}],
            )

    # Strict planning_conditions validation
    for bad_cond in (
        {"max_far": float("nan")},
        {"max_far": float("inf")},
        {"max_far": True},
        {"max_far": -1.5},
        {"max_height_m": False},
        {"max_height_m": -10.0},
        {"max_density_pct": -5.0},
        {"min_green_ratio_pct": float("nan")},
        {"min_setback_m": -2.0},
    ):
        with pytest.raises(ValueError):
            rebalance_unlocked_parcels_around_locks(
                parcel_geometry=parcel_geom,
                planning_conditions=bad_cond,
            )

    # M4: Non-bool `active` rejected
    for bad_active in ("false", "true", 0, 1, None):
        with pytest.raises(ValueError):
            rebalance_unlocked_parcels_around_locks(
                parcel_geometry=parcel_geom,
                active_locks=[{
                    "lock_id": "lk_nonbool_active",
                    "lock_kind": "keep_building_footprint",
                    "target_ref": "B1",
                    "geometry": b1_geom,
                    "params": {},
                    "active": bad_active,
                }],
            )


def test_i3_empty_dxf_audit_insufficient_data_emits_zero_false_deletions():
    """I3: Empty DXF audit (`status='insufficient_data'`) must short-circuit with 0 false DELETED_AI_BUILDING."""
    import ezdxf
    from io import StringIO

    doc = ezdxf.new("R2010")
    buf = StringIO()
    doc.write(buf)
    empty_audit = import_and_audit_dxf(buf.getvalue().encode("utf-8"), filename="empty.dxf")
    assert empty_audit["status"] == "insufficient_data"

    plane, ox, oy = _make_metric_plane()
    b1 = {"building_id": "B1", "role": "proposed", "height_m": 16.0, "floors": 5, "geometry": _rect_wgs84(plane, ox, oy, 10, 10, 30, 24)}
    diff = compute_human_edit_diff(baseline_buildings=[b1], imported_dxf_audit=empty_audit)
    assert diff["status"] == "insufficient_data"
    assert diff["reason_code"] == "EMPTY_MODELSPACE"
    assert diff["summary"]["deleted_count"] == 0
    assert diff["changes"] == []
    assert diff["proposed_locks"] == []


def test_i4_local_metric_scene_ir_pure_and_mixed_crs():
    """I4:
    - Pure LOCAL_METRIC SceneIR baseline & edited (no crs_epsg) diff cleanly in local meters.
    - Mixing LOCAL_METRIC SceneIR (no crs_epsg) with geographic inputs raises ValueError('MISSING_SCENE_CRS_EPSG').
    """
    local_base = {
        "metadata": {},
        "buildings": [
            {
                "building_id": "LB1",
                "role": "proposed",
                "height_m": 18.0,
                "floors": 6,
                "footprint_local_m": [[10.0, 10.0], [30.0, 10.0], [30.0, 24.0], [10.0, 24.0], [10.0, 10.0]],
            },
            {
                "building_id": "LB2",
                "role": "proposed",
                "height_m": 18.0,
                "floors": 6,
                "footprint_local_m": [[150.0, 100.0], [170.0, 100.0], [170.0, 114.0], [150.0, 114.0], [150.0, 100.0]],
            },
        ],
    }
    local_edit = {
        "metadata": {"crs_epsg": "LOCAL_METRIC"},
        "buildings": [
            {
                "building_id": "LB1",
                "role": "proposed",
                "height_m": 24.0,
                "floors": 8,
                "footprint_local_m": [[18.0, 10.0], [38.0, 10.0], [38.0, 24.0], [18.0, 24.0], [18.0, 10.0]],
            },
        ],
    }

    diff_local = compute_human_edit_diff(baseline_buildings=local_base, edited_buildings=local_edit)
    assert diff_local["status"] == "ok"
    assert diff_local["analysis_crs"] == "LOCAL_METRIC"
    assert diff_local["summary"]["moved_count"] == 1
    assert diff_local["summary"]["resized_count"] == 1
    assert diff_local["summary"]["deleted_count"] == 1
    moved = next(c for c in diff_local["changes"] if c["diff_kind"] == "MOVED_FOOTPRINT")
    assert moved["centroid_shift_m"] == pytest.approx(8.0, abs=0.01)

    # Mixed LOCAL_METRIC SceneIR + geographic WGS-84 edited building -> clear ValueError("MISSING_SCENE_CRS_EPSG")
    plane, ox, oy = _make_metric_plane()
    geo_bldg = {"building_id": "GB1", "height_m": 18.0, "floors": 6, "geometry": _rect_wgs84(plane, ox, oy, 10, 10, 30, 24)}
    with pytest.raises(ValueError, match="MISSING_SCENE_CRS_EPSG"):
        compute_human_edit_diff(baseline_buildings=local_base, edited_buildings=[geo_bldg])

    # Mixed LOCAL_METRIC SceneIR + geographic SP1 anchor -> clear ValueError("MISSING_SCENE_CRS_EPSG")
    corr_geo = _rect_wgs84(plane, ox, oy, 40.0, 20.0, 60.0, 45.0)
    with pytest.raises(ValueError, match="MISSING_SCENE_CRS_EPSG"):
        compute_human_edit_diff(
            baseline_buildings=local_base,
            edited_buildings=local_edit,
            sp1_anchors=[{"anchor_id": "anc_c", "kind": "corridor", "geometry": corr_geo}],
        )


def test_design_lock_store_forbids_omitting_confirmed_by_and_actor(tmp_path: Path):
    """C7 Sovereignty: omitting `confirmed_by` or `actor` MUST fail immediately (no silent default)."""
    plane, ox, oy = _make_metric_plane()
    store = HumanDesignLockStore(tmp_path, "proj_no_default_actor")
    sample_lock = {
        "lock_id": "lock_req_actor",
        "lock_kind": "keep_building_footprint",
        "target_ref": "B1",
        "geometry": _rect_wgs84(plane, ox, oy, 10, 10, 30, 24),
    }
    with pytest.raises(TypeError):
        store.confirm_locks(locks=[sample_lock])  # type: ignore[call-arg]

    store.confirm_locks(locks=[sample_lock], confirmed_by="human_ui")
    with pytest.raises(TypeError):
        store.deactivate_lock("lock_req_actor")  # type: ignore[call-arg]
