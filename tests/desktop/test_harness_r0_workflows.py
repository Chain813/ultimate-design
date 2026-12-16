"""Offline workflow acceptance. Synthetic survey coordinates, no model/network/store."""
from copy import deepcopy

import pytest
from pyproj import Transformer
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import transform

from desktop.backend.harness_r0 import s1, s2
from desktop.backend.harness_r0.contracts import digest
from desktop.backend.harness_r0.kernel import Run

VERSIONS = {"workspace_version": "v10", "boundary_revision": "b1", "permissions": "p1",
            "ruleset_rev": "renewal-1", "metrics_rev": "metrics-1"}


def run_for(scope, skill="renewal_variants", **kw):
    features = [f["properties"] for f in scope["features"]["features"]]
    allowed = {e for p in features for e in p.get("evidence_refs", [])}
    edges = (scope.get("walk_network") or {}).get("edges", [])
    allowed.update(e for edge in edges for e in edge.get("evidence_refs", []))
    return Run(skill, project_id="prj1", versions=kw.pop("versions", VERSIONS), scope_ref=scope["scope_ref"],
               feature_refs=[p["feature_ref"] for p in features], evidence=scope["evidence"],
               evidence_refs=sorted(allowed), can_save=True, **kw)


def feat(resource, name):
    return next(f for f in resource["features"]["features"] if f["properties"]["feature_ref"] == name)


def reproject(scope, dst):
    src = scope["crs"]
    tr = Transformer.from_crs(src, dst, always_xy=True)

    def recode(g):
        return mapping(transform(tr.transform, shape(g)))

    scope["boundary"] = recode(scope["boundary"])
    network = scope["walk_network"]
    for item in scope["features"]["features"] + network["nodes"] + network["edges"]:
        item["geometry"] = recode(item["geometry"])
    network["crs"] = scope["crs"] = dst
    return scope


def ab(scope, action=None, run=None):
    proposal = s1.demo_proposal()
    if action is not None:
        proposal["variants"][0]["actions"] = [action]
    return s1.preview_variants(run or run_for(scope), scope, proposal)


def diag(scope, params=None):
    return s2.run_diagnostic(run_for(scope, "street_diagnosis"), scope, params)


def can_save(run, comp, **kw):
    args = {"project_id": "prj1", "versions": VERSIONS, "human_confirmed": True, **kw}
    return run.can_adopt(comp["adoption_receipt"], comp["actions"], **args)


@pytest.mark.parametrize("crs", ["EPSG:4326", "EPSG:32651", "EPSG:3857"])
def test_equal_od_source_is_immutable_and_proposals_never_become_actual_walks(crs):
    scope = reproject(s1.demo_scope(), crs)
    original = deepcopy(scope)
    run = run_for(scope)
    preview = ab(scope, run=run)
    assert preview["status"] == "ok"
    assert preview["snapshot_ref"] == run.snapshot_ref
    assert preview["action_refs"] == ["A1", "A2", "B1", "B2"]
    assert "adoption_receipt" not in preview
    assert [v["variant"] for v in preview["variants"]] == ["A", "B"]
    for label, dist, area in (("A", 100, 0), ("B", 130, 300)):
        m = preview["metrics"][label]
        assert m["walk_request"] == scope["walk_request"]
        assert m["analysis_crs"] == "EPSG:32651"
        assert m["baseline_distance_m"] == pytest.approx(160, abs=.01)
        assert m["walk_distance_m"] == pytest.approx(160, abs=.01)
        assert m["walk_delta_m"] == 0
        assert m["walk_edge_refs"] == ["e0", "e1", "e2"]
        assert m["conditional_distance_m"] == pytest.approx(dist, abs=.01)
        assert m["conditional_delta_m"] == pytest.approx(dist - 160, abs=.01)
        assert m["public_space_m2"] == pytest.approx(area, abs=.01)
        assert m["footprint_delta_m2"] == 0
        assert m["discussion_ratio_hypothetical"] is None
    assert scope == original
    assert diag(scope)["issues"] == ["road_00"]


def test_recompile_c_conflict_rejection_and_approval_bound_to_exact_receipt():
    scope = s1.demo_scope()
    run = run_for(scope)
    preview = ab(scope, run=run)
    conflict = s1.validate_composite(run, scope, ["A2", "B1"], preview=preview)
    assert conflict["status"] == "blocked"
    assert conflict["reason_code"] == "PATH_COURTYARD_CONFLICT"
    assert conflict["metrics"]["public_space_m2"] is None
    assert conflict["metrics"]["conditional_distance_m"] is None
    assert not can_save(run, conflict)
    good = s1.validate_composite(run, scope, ["B2", "A1"], preview=preview)
    assert good["action_refs"] == ["A1", "B2"]
    assert good["variant"] == "C" and good["status"] == "ok"
    assert good["metrics"]["conditional_distance_m"] == pytest.approx(130, abs=.01)
    assert good["metrics"]["public_space_m2"] == 0
    assert good["action_set_sha256"] == digest(good["actions"])
    assert all(r["investment"] is None for r in good["stage11_preview"])
    assert can_save(run, good)
    assert not can_save(run, good, human_confirmed=False)
    forged = deepcopy(good)
    forged["actions"][0]["op"] = "repair"
    assert not can_save(run, forged)
    second = s1.validate_composite(run, scope, ["B1"], preview=preview)
    assert can_save(run, second) and not can_save(run, good)
    assert not can_save(run, second, versions={**VERSIONS, "metrics_rev": "changed"})
    assert ab(scope, run=run)["status"] == "stale"


@pytest.mark.parametrize("bad", [[], ["A0"], ["A1", "A1"], [{"op": "connect"}], "A1"])
def test_only_local_unique_action_refs(bad):
    scope = s1.demo_scope()
    run = run_for(scope)
    result = s1.validate_composite(run, scope, bad, preview=ab(scope, run=run))
    assert result["reason_code"] == "UNKNOWN_OR_DUPLICATE_ACTION"


def test_dependency_removed_from_valid_parent_rechecked_in_c():
    scope = s1.demo_scope()
    feat(scope, "area_03")["properties"]["requires_feature_refs"] = ["gate_01"]
    run = run_for(scope)
    preview = ab(scope, run=run)
    assert preview["status"] == "ok"
    out = s1.validate_composite(run, scope, ["A2"], preview=preview)
    assert out["reason_code"] == "DEPENDENCY_MISSING"
    assert not can_save(run, out)


def test_modified_scope_and_wrong_run_cannot_reuse_prior_receipt():
    scope = s1.demo_scope()
    run = run_for(scope)
    original = ab(scope, run=run)
    other = run_for(scope)
    assert s1.validate_composite(other, scope, ["A2"], preview=original)["status"] == "stale"
    feat(scope, "gate_01")["properties"]["open_conditions"] = ["10:00-18:00"]
    assert s1.validate_composite(run, scope, ["A2"], preview=original)["status"] == "stale"


@pytest.mark.parametrize("name,value,status", [
    ("confirmed", False, "insufficient_data"), ("boundary", None, "insufficient_data"),
    ("crs", None, "insufficient_data"), ("crs", "invalid", "insufficient_data"),
    ("stale", True, "stale"), ("offset_suspected", True, "stale"),
])
def test_unreliable_inputs_never_use_demo_fallback(name, value, status):
    scope = s1.demo_scope()
    scope[name] = value
    for out in (ab(scope), diag(scope)):
        assert out["status"] == status and out["artifact_ref"] is None


@pytest.mark.parametrize("skill", ["renewal_variants", "street_diagnosis"])
def test_permission_cancel_and_skill_isolation(skill):
    scope = s1.demo_scope()

    def evaluate(run):
        return ab(scope, run=run) if skill == "renewal_variants" else s2.run_diagnostic(run, scope)

    assert evaluate(run_for(scope, skill, brief_confirmed=False))["reason_code"] == "PREVIEW_DENIED"
    run = run_for(scope, skill)
    run.cancel()
    assert evaluate(run)["reason_code"] == "CANCELLED"
    run = run_for(scope, skill)
    assert not run.check("other", VERSIONS)
    assert evaluate(run)["status"] == "stale"
    other = "street_diagnosis" if skill == "renewal_variants" else "renewal_variants"
    assert evaluate(run_for(scope, other))["reason_code"] == "WRONG_SKILL"



@pytest.mark.parametrize("op,ref,reason", [
    ("demolish", "bldg_02", "OP_NOT_ALLOWED"),
    ("overwrite", "bldg_02", "OP_NOT_ALLOWED"),
    ("repair", "missing", "UNKNOWN_FEATURE"),
    ("repair", "road_00", "WRONG_ACTION_TARGET"),
    ("discuss_removal", "bldg_01", "LOCKED_OR_PROTECTED"),
])
def test_no_write_vocabulary_and_protection_is_absolute(op, ref, reason):
    out = ab(s1.demo_scope(), {"op": op, "feature_ref": ref})
    assert out["status"] == "blocked" and out["reason_code"] == reason


def test_no_model_ids_geometry_unrelated_evidence_or_adoption_flags():
    scope = s1.demo_scope()
    action = {"op": "repair", "feature_ref": "bldg_02"}
    for spoof in ({"status": "ok"}, {"id": "A1"}, {"geometry": {}}, {"origin": "human"}):
        assert ab(scope, action | spoof)["status"] == "blocked"
    assert ab(scope, action | {"evidence_refs": ["ev_gate_01"]})["reason_code"] == "EVIDENCE_OBJECT_MISMATCH"
    assert ab(scope, action | {"evidence_refs": ["ev_999"]})["reason_code"] == "UNKNOWN_EVIDENCE"


def test_conditional_west_not_counted_as_verified_real_world_improvement():
    scope = s1.demo_scope()
    scope["walk_request"].update(start_ref="gate_05", end_ref="gate_01")
    action = {"op": "connect", "start_ref": "gate_05", "end_ref": "gate_01",
              "corridor_ref": "area_06", "width_m": 2.5}
    out = ab(scope, action)
    assert out["reason_code"] == "ACCESS_UNVERIFIED"
    a = out["metrics"]["A"]
    assert a["baseline_distance_m"] is None and a["walk_distance_m"] is None
    assert a["conditional_distance_m"] == pytest.approx(12, abs=.01)
    assert a["conditional_delta_m"] is None and a["walk_delta_m"] is None
    assert any(x["reason_code"] == "ACCESS_UNVERIFIED" for x in out["survey_items"])


def test_night_gate_and_closed_corridor_override_nearby_candidate():
    scope = s1.demo_scope()
    feat(scope, "gate_02")["properties"]["open_conditions"] = ["08:00-18:00"]
    assert ab(scope)["status"] == "ok"
    scope["walk_request"]["time"] = "18:00"
    result = ab(scope)
    assert result["reason_code"] == "ACCESS_CLOSED"
    assert result["metrics"]["A"]["conditional_distance_m"] is None
    scope["walk_request"]["time"] = "10:00"
    feat(scope, "area_03")["properties"]["open_conditions"] = ["03:00-05:00"]
    assert ab(scope)["reason_code"] == "ACCESS_CLOSED"


def test_missing_network_no_fabrication_and_notes_only_still_possible():
    scope = s1.demo_scope()
    scope.update(walk_network=None, walk_request=None)
    props = feat(scope, "bldg_02")["properties"]
    props.update(protected=None, protection_status="unknown", verified=False)
    check = ab(scope, {"op": "repair", "feature_ref": "bldg_02"})
    assert check["variants"][0]["reason_code"] == "PROTECTION_UNVERIFIED"
    assert check["variants"][1]["reason_code"] == "WALK_NETWORK_MISSING"
    run = run_for(scope)
    out = ab(scope, {"op": "needs_verification", "feature_ref": "bldg_02"}, run)
    comp = s1.validate_composite(run, scope, ["A1"], preview=out)
    assert comp["status"] == "ok" and comp["metrics"]["baseline_distance_m"] is None
    assert comp["survey_items"][0]["reason_code"] == "VERIFY_ON_SITE"


def test_complete_building_denominator_required_and_keep_remove_mutual_exclusion():
    scope = s1.demo_scope()
    scope["building_inventory_complete"] = True
    proposal = s1.demo_proposal()
    proposal["variants"][0]["actions"] = [{"op": "repair", "feature_ref": "bldg_02"}]
    proposal["variants"][1]["actions"] = [{"op": "discuss_removal", "feature_ref": "bldg_02"}]
    feat(scope, "bldg_02")["properties"].update(floor_area_verified=True, floor_area_m2=20)
    out = s1.preview_variants(run_for(scope), scope, proposal)
    assert out["metrics"]["B"]["discussion_ratio_hypothetical"] is None
    feat(scope, "bldg_01")["properties"].update(floor_area_verified=True, floor_area_m2=80)
    run = run_for(scope)
    out = s1.preview_variants(run, scope, proposal, origin="ai")
    assert out["metrics"]["B"]["discussion_ratio_hypothetical"] == .2
    comp = s1.validate_composite(run, scope, ["A1", "B1"], preview=out)
    assert comp["reason_code"] == "KEEP_REMOVE_CONFLICT"
    assert not can_save(run, comp)
    comp = s1.validate_composite(run, scope, ["B1"], preview=out)
    assert comp["stage11_preview"][0]["mode"] == "discussion_only"
    assert comp["actions"][0]["origin"] == "ai" and comp["metrics"]["footprint_delta_m2"] == 0


def test_whole_buffer_corridor_and_study_hole_are_not_clipped():
    scope = reproject(s1.demo_scope(), "EPSG:32651")
    proposal = s1.demo_proposal()
    proposal["variants"][0]["actions"][1]["width_m"] = 10
    assert s1.preview_variants(run_for(scope), scope, proposal)["reason_code"] == "OUTSIDE_CORRIDOR"
    hole = box(684088, 4854050.5, 684089, 4854051)
    scope["boundary"] = mapping(shape(scope["boundary"]).difference(hole))
    assert ab(scope)["reason_code"] == "OUTSIDE_SCOPE"


def test_uid_requires_business_key_uniqueness_and_identical_geometry():
    geom = box(0, 0, 2, 2)

    def uid(g, **override):
        options = {"business_id": True, "unique": True, **override}
        return s1.stable_uid("buildings", "survey_01", "building17", mapping(g), "EPSG:32651", **options)

    assert uid(geom) and uid(geom) == uid(geom.reverse())
    assert uid(geom) != uid(box(0, 0, 2.1, 2))
    assert uid(geom, business_id=False) is None and uid(geom, unique=False) is None


def test_rejected_revision_invalidates_previous_adoption():
    scope = s1.demo_scope()
    run = run_for(scope)
    first = s1.validate_composite(run, scope, ["A1"], preview=ab(scope, run=run))
    assert can_save(run, first)
    assert ab(scope, {"op": "demolish", "feature_ref": "bldg_02"}, run)["status"] == "blocked"
    assert not can_save(run, first)



def test_screening_mean_not_point_missing_not_zero_and_no_footfall_claim():
    scope = s1.demo_scope()
    before = digest(scope)
    result = diag(scope)
    assert result["status"] == "ok"
    assert result["artifact_type"] == "issue_list"
    assert "variants" not in result and "adoption_receipt" not in result
    assert result["issues"] == ["road_00"] and "并非实测人流" in result["notice"]
    assert result["metrics"]["coverage"] == {"total": 10, "matched": 10, "excluded": 0}
    assert result["metrics"]["unknown_count"] == 1
    assert result["metrics"]["r800_cutoff"] == 9
    road0 = feat(result, "road_00")["properties"]
    assert road0["gvi_pct"] == 10 and road0["sample_count"] == 2 and road0["priority"]
    assert set(road0["sample_refs"]) == {"gvi_00", "gvi_extra"}
    assert set(road0["evidence_refs"]) == {"ev_road_00", "ev_gvi_00", "ev_gvi_extra"}
    road1 = feat(result, "road_01")["properties"]
    assert road1["gvi_pct"] is None and road1["sample_count"] == 0
    assert not road1["priority"] and road1["reason_code"] == "NO_MATCHED_SAMPLES"
    assert len(result["survey_items"]) == 2 and digest(scope) == before


@pytest.mark.parametrize("value,mean,selected", [(0, 0, True), (.5, .5, True), (15, 15, False),
                                                (None, None, False), (101, None, False), (False, None, False)])
def test_percentage_unit_and_strict_threshold(value, mean, selected):
    scope = s1.demo_scope()
    for key in ["gvi_00", "gvi_extra"]:
        feat(scope, key)["properties"]["gvi_pct"] = value
    result = diag(scope)
    row = feat(result, "road_00")["properties"]
    assert row["gvi_pct"] == mean and row["priority"] is selected


def test_ties_inclusive_before_cap_then_more_critical_lower_gvi_wins():
    scope = s1.demo_scope()
    for i in (2, 3, 4, 5):
        feat(scope, f"road_{i:02}")["properties"]["r800"] = 9
        feat(scope, f"gvi_{i:02}")["properties"]["gvi_pct"] = i
    result = diag(scope)
    assert result["metrics"]["eligible_count"] == 5
    assert result["issues"] == ["road_00", "road_02", "road_03"]


def test_ambiguous_sample_and_unverified_street_cannot_contaminate_neighbour():
    scope = reproject(s1.demo_scope(), "EPSG:32651")
    feat(scope, "gvi_00")["geometry"] = mapping(Point(684070, 4854109))
    feat(scope, "road_02")["properties"]["verified"] = False
    result = diag(scope)
    assert {"point_ref": "gvi_00", "reason_code": "ambiguous"} in result["excluded_samples"]
    assert feat(result, "road_00")["properties"]["gvi_pct"] == 12
    gap = feat(result, "road_02")["properties"]
    assert gap["r800"] is None and gap["reason_code"] == "MISSING_R800"
    assert feat(result, "road_01")["properties"]["sample_count"] == 0


def test_no_samples_geometry_errors_parameters_and_no_fake_traffic():
    scope = s1.demo_scope()
    for f in scope["features"]["features"]:
        if f["properties"]["kind"] == "gvi":
            f["properties"]["gvi_pct"] = None
    result = diag(scope)
    assert result["status"] == "insufficient_data" and result["issues"] == []
    assert result["metrics"]["unknown_count"] == 10
    assert all(f["properties"]["gvi_pct"] is None for f in result["features"]["features"])
    assert diag(scope, {"top_pct": False})["status"] == "blocked"
    assert diag(scope, {"geometry": {}})["status"] == "blocked"
    feat(scope, "road_00")["geometry"] = {"type": "LineString", "coordinates": []}
    assert diag(scope)["reason_code"] == "INVALID_ROAD_GEOMETRY"


def test_closed_second_gate_overrules_unknown_first_gate_and_existing_routes():
    scope = s1.demo_scope()
    scope["evidence"]["gate_01"]["gate_access"]["verified"] = False
    scope["evidence"]["gate_02"]["gate_access"]["access"] = "closed"
    result = ab(scope)
    assert result["action_receipts"][1]["reason_code"] == "ACCESS_CLOSED"
    for m in result["metrics"].values():
        assert m["walk_distance_m"] is None and m["conditional_distance_m"] is None
        assert m["baseline_distance_m"] is None


def test_missing_court_permission_is_not_zero_new_space():
    scope = s1.demo_scope()
    scope["evidence"]["court_04"]["courtyard_access"]["expired"] = True
    result = ab(scope)
    assert result["variants"][1]["reason_code"] == "ACCESS_UNVERIFIED"
    assert result["metrics"]["B"]["public_space_m2"] is None


@pytest.mark.parametrize("geometry", [
    {"type": "Point"}, {"type": "Point", "coordinates": [float("nan"), 44]}, ["not_geometry"],
])
def test_invalid_gate_returns_safe_receipt(geometry):
    scope = s1.demo_scope()
    feat(scope, "gate_01")["geometry"] = geometry
    result = ab(scope)
    assert result["status"] == "insufficient_data"
    assert not any(r["status"] == "ok" for r in result.get("action_receipts", []) if r["id"] in {"A1", "A2"})


def test_reimport_requires_unique_business_ids_else_snapshot_anchor():
    scope = s1.demo_scope()
    action = {"op": "repair", "feature_ref": "bldg_02"}
    result = ab(scope, action)
    assert result["action_receipts"][0]["identity_status"] == "exact"
    feat(scope, "bldg_01")["properties"]["source_feature_ref"] = "bldg_02"
    row = ab(scope, action)["action_receipts"][0]
    assert row["identity_status"] == "snapshot_only" and row["stable_uid"] is None
    assert row["anchor_ref"].startswith("anchor_")


@pytest.mark.parametrize("skill", ["renewal_variants", "street_diagnosis"])
def test_changed_in_memory_source_with_unchanged_handles_is_stale(skill):
    scope = s1.demo_scope()
    run = run_for(scope, skill, versions={**VERSIONS, "scope_digest": digest(scope)})
    feat(scope, "gvi_00")["properties"]["gvi_pct"] = 99
    result = ab(scope, run=run) if skill == "renewal_variants" else s2.run_diagnostic(run, scope)
    assert result["status"] == "stale"


def test_route_cannot_use_edge_through_unlisted_source_building():
    scope = reproject(s1.demo_scope(), "EPSG:32651")
    feat(scope, "bldg_01")["geometry"] = mapping(box(684030, 4854018, 684039, 4854022))
    results = ab(scope)
    for label, condition in (("A", 100), ("B", 130)):
        metrics = results["metrics"][label]
        assert metrics["baseline_distance_m"] is None
        assert metrics["walk_distance_m"] is None
        assert metrics["conditional_distance_m"] == pytest.approx(condition, abs=.01)
        assert metrics["conditional_delta_m"] is None


def test_network_cannot_use_foreign_evidence_and_returns_trusted_provenance():
    scope = s1.demo_scope()
    run = run_for(scope)
    result = ab(scope, run=run)
    assert set(result["metrics"]["A"]["walk_evidence_refs"]) <= set(result["evidence_refs"])
    scope["walk_network"]["edges"][0]["evidence_refs"] = ["ev_other_project"]
    denied = ab(scope, run=run)
    assert denied["reason_code"] == "EVIDENCE_DENIED"
    assert "ev_other_project" not in str(denied)


def test_protection_proof_can_overrule_unlocked_building_property():
    scope = s1.demo_scope()
    status = scope["evidence"]["bldg_02"]["protection_status"]
    status["protected"] = True
    assert ab(scope, {"op": "repair", "feature_ref": "bldg_02"})["reason_code"] == "LOCKED_OR_PROTECTED"
    status.update(protected=False, expired=True)
    assert ab(scope, {"op": "reuse", "feature_ref": "bldg_02"})["reason_code"] == "PROTECTION_UNVERIFIED"


def test_offline_gate_evidence_repair_preview_and_human_confirmation_use_one_workflow():
    from desktop.backend.harness_r0.provider import OfflineProvider, build_context, run_assistant

    scope = s1.demo_scope()
    run = run_for(scope)
    context = build_context(run, scope["features"])
    assert "coordinates" not in str(context)
    request = {"schema_version": "planning.request.v1", "intent": "request_evidence",
               "scope_ref": scope["scope_ref"], "feature_refs": ["gate_01"],
               "evidence_kind": "gate_access", "purpose": "walk_variant"}
    expected = s1.demo_proposal()
    first = deepcopy(expected)
    first["variants"][1]["actions"][0] = {"op": "repair", "feature_ref": "bldg_01"}
    patch = {"mode": "patch_actions", "scope_ref": scope["scope_ref"],
             "replacements": [{"id": "B1", "action": expected["variants"][1]["actions"][0]}]}
    fixture = OfflineProvider([request, first, patch])
    observed = []

    def preview(data):
        out = s1.preview_variants(run, scope, data, origin="ai")
        observed.append(out["reason_code"])
        return out

    result = run_assistant(run, context, fixture, preview=preview)
    assert result["mode"] == "offline_fixture" and run.request_count == 3
    assert observed == ["LOCKED_OR_PROTECTED", "OK"]
    assert result["proposal"] == expected and result["receipt"]["facts"][0]["access"] == "open"
    assert all(row["origin"] == "ai" for row in result["preview"]["action_receipts"])
    conflicting = s1.validate_composite(run, scope, ["A2", "B1"], preview=result["preview"])
    assert not can_save(run, conflicting) and conflicting["reason_code"] == "PATH_COURTYARD_CONFLICT"
    final = s1.validate_composite(run, scope, ["A1", "B2"], preview=result["preview"])
    assert not can_save(run, final, human_confirmed=False) and can_save(run, final)
