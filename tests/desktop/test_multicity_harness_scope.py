"""Independent field and boundary checks; all measurements in these tests are synthetic."""
from copy import deepcopy
import json
import sqlite3

from fastapi import HTTPException
import pytest
from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import LineString, box, mapping, shape
from shapely.ops import transform

from desktop.backend.harness_r0 import s1, s2
from desktop.backend.harness_r0.field_data import with_field_data
from desktop.backend.harness_r0.kernel import Run
from desktop.backend.harness_r0.scope import _explicit_layer, _syntax_eligible
from src.core.spatial_engine_v2 import _clip_syntax_rows


def _row(rid, coords):
    line = LineString(coords)
    return (rid, "OSM", "street", "residential", 50000, *line.bounds,
            json.dumps(mapping(line)), "user", "F", "F", 0)


def test_computation_and_output_domains_do_not_share_external_nodes():
    common = (104.003, 30.001)
    rows = [_row(1, [(104.001, 30.001), common]),
            _row(2, [(104.001, 30.002), common]),
            _row(3, [(104.003, 30.001), (104.004, 30.001)])]
    area = box(104, 30, 104.002, 30.003)
    clipped, source, display = _clip_syntax_rows(rows, area, area)
    assert source == {1: 1, 2: 2} and set(display) == {1, 2}
    assert len(clipped) == 2 and all(0 < row[4] < 155 for row in clipped)
    assert not display[1].intersects(display[2])
    assert all(area.covers(shape(json.loads(row[9]))) for row in clipped)
    context, source, display = _clip_syntax_rows(rows, area.buffer(0.003), area)
    assert len(context) == 3 and set(display) == {1, 2}
    assert all(area.covers(g) for g in display.values())
    assert shape(json.loads(context[0][9])).intersects(shape(json.loads(context[1][9])))


def test_holes_tangencies_and_coincident_streets():
    study = box(104, 30, 104.01, 30.01).difference(box(104.004, 30.004, 104.006, 30.006))
    rows = [_row(1, [(103.99, 30.005), (104.02, 30.005)]),
            _row(2, [(103.999, 30), (104, 30)]),
            _row(3, [(103.99, 30), (104.001, 30), (104.007, 30), (104.02, 30)])]
    parts, links, visible = _clip_syntax_rows(rows, study, study)
    assert sorted(links.values()) == [1, 1, 3] and len(parts) == 3
    assert len({x[0] for x in parts}) == len(parts)
    assert all(study.covers(g) for g in visible.values())
    assert all(0 < x[4] < 980 for x in parts)


def _run(scope, skill="renewal_variants"):
    fs = [f["properties"] for f in scope["features"]["features"]]
    ev = {r for f in fs for r in f["evidence_refs"]}
    ev.update(r for edge in (scope.get("walk_network") or {}).get("edges", []) for r in edge["evidence_refs"])
    return Run(skill, project_id="audit", versions={"workspace_version": 1, "boundary_revision": "b",
               "permissions": "p", "ruleset_rev": "r", "metrics_rev": "m"}, scope_ref=scope["scope_ref"],
               feature_refs=[f["feature_ref"] for f in fs], evidence=scope["evidence"],
               evidence_refs=sorted(ev), can_save=True)


def _building_scope():
    src = s1.demo_scope()
    feature = next(f for f in src["features"]["features"] if f["properties"]["feature_ref"] == "bldg_02")
    feature["properties"] = dict(feature_ref="bldg_02", kind="building", evidence_refs=["inventory_1"],
                                 locked=False, verified=False, protection_status="unknown")
    src.update(walk_network=None, walk_request=None, evidence={}, features=s1._fc([feature]))
    proof = dict(type="Feature", geometry=deepcopy(feature["geometry"]),
                 properties=dict(feature_ref="bldg_02", kind="building", protection_status="clear", verified=True,
                                 condition_verified=True, evidence_source="synthetic-test-document"))
    return src, dict(source_ref="survey", human_verified=True, features=s1._fc([proof]))


def _preview(scope, op="repair"):
    run = _run(scope)
    proposal = {"scope_ref": scope["scope_ref"], "mode": "full_proposal", "variants": [
        {"label": key, "actions": [{"op": verb, "feature_ref": "bldg_02"}]}
        for key, verb in [("A", op), ("B", "reuse")]]}
    return s1.preview_variants(run, scope, proposal)


def test_building_only_evidence_supports_concepts_not_walk_or_floor_estimates():
    scope, attachment = _building_scope()
    assert _preview(scope)["reason_code"] == "PROTECTION_UNVERIFIED"
    reviewed = with_field_data(scope, attachment)
    result = _preview(reviewed)
    assert result["status"] == "ok"
    assert "synthetic-test-document" not in str(reviewed)
    assert result["metrics"]["A"]["baseline_distance_m"] is None
    assert result["metrics"]["A"]["discussion_ratio_hypothetical"] is None
    assert _preview(scope)["reason_code"] == "PROTECTION_UNVERIFIED"
    attachment["features"]["features"][0]["properties"]["protection_status"] = "protected"
    assert _preview(with_field_data(scope, attachment))["reason_code"] == "LOCKED_OR_PROTECTED"


@pytest.mark.parametrize("defect", ["evidence", "condition", "mismatch", "duplicate", "foreign", "locked", "pair"])
def test_never_auto_promote_an_unreviewed_building(defect):
    scope, attachment = _building_scope()
    note = attachment["features"]["features"][0]
    if defect == "evidence":
        note["properties"]["evidence_source"] = " "
    elif defect == "condition":
        note["properties"]["condition_verified"] = False
    elif defect == "mismatch":
        note["geometry"] = mapping(translate(shape(note["geometry"]), xoff=0.00001))
    elif defect == "duplicate":
        attachment["features"]["features"].append(note)
    elif defect == "foreign":
        note["properties"]["feature_ref"] = "other_id"
    elif defect == "locked":
        scope["features"]["features"][0]["properties"]["locked"] = True
    elif defect == "pair":
        attachment["walk_network"] = {}
    with pytest.raises(HTTPException) as exc:
        with_field_data(scope, attachment)
    assert exc.value.status_code == 422


def test_straddling_building_allows_note_only_without_cutting():
    scope, _ = _building_scope()
    b = scope["features"]["features"][0]
    b["properties"].update(locked=True, crosses_boundary=True)
    g = shape(b["geometry"])
    scope["boundary"] = mapping(box(g.centroid.x, g.bounds[1]-.0001, g.bounds[2]+.0001, g.bounds[3]+.0001))
    preview = _preview(scope, "needs_verification")
    assert preview["variants"][0]["status"] == "ok"
    assert preview["variants"][0]["action_receipts"][0]["read_only"] is True
    assert shape(preview["variants"][0]["features"]["features"][0]["geometry"]).equals(g)
    assert preview["variants"][1]["reason_code"] == "LOCKED_OR_PROTECTED"
    assert _preview(scope, "discuss_removal")["variants"][0]["status"] == "blocked"


def test_explicit_layer_ignores_seed_no_record_and_mismatched_count():
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("CREATE TABLE roads(id int); INSERT INTO roads VALUES (1);"
                         "CREATE TABLE stage_bus(stage_code text,key text,payload_json text);")
        assert not _explicit_layer(db, "roads")
        db.execute("INSERT INTO stage_bus VALUES ('00','layer_source_roads',?)",
                   (json.dumps(dict(file="anonymous.geojson", count=1)),))
        assert _explicit_layer(db, "roads")
        db.execute("INSERT INTO roads VALUES (2)")
        assert not _explicit_layer(db, "roads")
    finally:
        db.close()


@pytest.mark.parametrize("zone,longitude,latitude", [(32648, 104.06, 30.66), (32756, 151.2, -33.88),
                                                    (32610, -122.68, 45.52), (32643, 76.1, 39.4),
                                                    (32650, 119.99947, 30.5), (32756, 150.0001, -0.0005)])
def test_identical_control_layout_across_hemispheres(zone, longitude, latitude):
    scope = s1.demo_scope()
    xy = Transformer.from_crs(4326, 32651, always_xy=True)
    center = Transformer.from_crs(4326, zone, always_xy=True).transform(longitude, latitude)
    ll = Transformer.from_crs(zone, 4326, always_xy=True)

    def recode(g):
        original = transform(xy.transform, shape(g))
        shifted = translate(original, xoff=center[0]-684000, yoff=center[1]-4854000)
        return mapping(transform(ll.transform, shifted))

    scope["boundary"] = recode(scope["boundary"])
    net = scope["walk_network"]
    for item in scope["features"]["features"] + net["nodes"] + net["edges"]:
        item["geometry"] = recode(item["geometry"])
    run = _run(scope)
    preview = s1.preview_variants(run, scope, s1.demo_proposal())
    assert preview["status"] == "ok"
    for key, estimate in [("A", 100), ("B", 130)]:
        metrics = preview["metrics"][key]
        assert metrics["analysis_crs"] == f"EPSG:{zone}"
        assert metrics["baseline_distance_m"] == pytest.approx(160, abs=0.01)
        assert metrics["conditional_distance_m"] == pytest.approx(estimate, abs=0.01)
    assert s1.validate_composite(run, scope, ["A2", "B1"], preview=preview)["status"] == "blocked"
    assert s1.validate_composite(run, scope, ["A1", "B2"], preview=preview)["status"] == "ok"
    assert s2.run_diagnostic(_run(scope, "street_diagnosis"), scope)["issues"] == ["road_00"]


def test_road_name_is_not_proof_of_origin_or_walkability():
    road = dict(data_source="user", planning_label=False, int_r800=12)
    defaults = dict(roads_imported=True, osm_included=False)
    assert _syntax_eligible(road, **defaults)
    assert not _syntax_eligible(road, roads_imported=False, osm_included=False)
    assert not _syntax_eligible(dict(road, data_source="demo"), **defaults)
    assert not _syntax_eligible(dict(road, planning_label=True), **defaults)
    assert not _syntax_eligible(dict(road, data_source=None), **defaults)
    context = dict(road, data_source="osm_context")
    assert not _syntax_eligible(context, **defaults)
    assert _syntax_eligible(context, roads_imported=False, osm_included=True)


@pytest.mark.parametrize("case", ["party_wall", "overlap", "protected", "locked", "evidence_protected"])
def test_in_place_repair_along_an_ordinary_party_wall(case):
    scope, attachment = _building_scope()
    b = scope["features"]["features"][0]
    x, y, right, top = shape(b["geometry"]).bounds
    width = (right - x) / 10
    body = box(x, y, x + 3 * width, top)
    b["geometry"] = mapping(body)
    attachment["features"]["features"][0]["geometry"] = mapping(body)
    scope = with_field_data(scope, attachment)
    neighbour = box(x + (2.9 if case == "overlap" else 3) * width, y, right, top)
    props = dict(feature_ref="neighbour", kind="building", evidence_refs=["inventory_1"],
                 locked=case == "locked", verified=False,
                 protection_status="protected" if case == "protected" else "unknown")
    if case == "evidence_protected":
        scope["evidence"]["neighbour"] = {"protection_status": {"protected": True, "verified": True, "evidence_refs": ["inventory_1"]}}
    scope["features"]["features"].append(dict(type="Feature", properties=props, geometry=mapping(neighbour)))
    result = _preview(scope)
    assert [v["reason_code"] for v in result["variants"]] == [
        "OK" if case == "party_wall" else "LOCKED_CONFLICT"
    ] * 2


def _zone_join(coords, *, source="EPSG:4326", **kwargs):
    from desktop.backend.harness_r0 import spatial
    xy = Transformer.from_crs(4326, source, always_xy=True).transform
    roads = [{"road_ref": f"r{n}", "geometry": mapping(transform(
        xy, LineString([(x - 0.00001, y - 0.00001), (x + 0.00001, y + 0.00001)])))}
        for n, (x, y) in enumerate(coords)]
    samples = [{"point_ref": f"p{n}", "geometry": {"type": "Point", "coordinates": xy(x, y)}}
               for n, (x, y) in enumerate(coords)]
    return spatial.spatial_join_nearest(samples, roads, source, **kwargs)


@pytest.mark.parametrize("source", ["EPSG:4326", "OGC:CRS84", "EPSG:3857"])
@pytest.mark.parametrize("coords", [
    [(119.9999, 30.5), (120.0001, 30.5)],
    [(150.0001, -33.8), (149.9999, -33.8)],
    [(31.5, -0.0001), (31.5, 0.0001)],
    [(179.999, -16.8), (179.9995, -16.8)],
])
def test_auto_utm_keeps_small_seam_studies_in_one_metric_plane(coords, source):
    for pair in (coords, coords[::-1]):
        result = _zone_join(pair, source=source)
        assert result["status"] == "ok"
        assert result["analysis_crs"].startswith("EPSG:327" if pair[0][1] < 0 else "EPSG:326")
        assert [(r["point_ref"], r["road_ref"]) for r in result["matched"]] == [("p0", "r0"), ("p1", "r1")]


@pytest.mark.parametrize("coords,explicit", [
    ([(119.9999, 30.5), (120.0001, 30.5)], "EPSG:32650"),
    ([(119.9999, 30.5), (120.0001, 30.5)], "EPSG:32651"),
    ([(119.9999, 30.5), (120.0501, 30.5)], None),
    ([(119.9999, 30.5), (120.0001, 31.5)], None),
    ([(179.9999, 30.5), (-179.9999, 30.5)], None),
    ([(119.9999, 83.999), (120.0001, 84.001)], None),
])
def test_crossing_is_not_permission_for_wrong_zone_or_large_extents(coords, explicit):
    result = _zone_join(coords, analysis_crs=explicit)
    assert result["status"] == "insufficient_data" and not result["matched"]


def test_unwrapped_antimeridian_and_broad_crossing_are_not_local():
    from desktop.backend.harness_r0.spatial import union_area
    seam = mapping(box(119.9997, 30.5, 120.0001, 30.5001))
    assert union_area([seam], "EPSG:4326")["status"] == "ok"
    assert union_area([seam], "EPSG:4326", analysis_crs="EPSG:32650")["area_m2"] is None
    for x1, x2 in [(-179.999, 179.999), (119.88, 120.12)]:
        result = union_area([mapping(box(x1, -17.01, x2, -17.0))], "EPSG:4326")
        assert result["area_m2"] is None and result["status"] == "insufficient_data"


def test_seam_walk_metric_does_not_jump_between_northings():
    from desktop.backend.harness_r0.spatial import shortest_walk
    coords = [(31.5, -0.0001), (31.5, 0.0001)]
    nodes = [dict(node_ref=n, level=0, geometry={"type": "Point", "coordinates": p})
             for n, p in zip(["a", "b"], coords)]
    edge = dict(edge_ref="walk", from_ref="a", to_ref="b", geometry=mapping(LineString(coords)),
                level=0, bidirectional=True, access_status="verified", evidence_refs=["synthetic"],
                open_conditions="always")
    result = shortest_walk(dict(nodes=nodes, edges=[edge], crs="EPSG:4326"), "a", "b", {})
    assert result["distance_m"] == pytest.approx(22.115, abs=0.025)


@pytest.mark.parametrize("case,reason", [
    ("missing_node_level", "level_unknown"),
    ("missing_edge_level", "level_unknown"),
    ("missing_direction", "direction_unknown"),
    ("stitched", "unverified_connection"),
    ("inferred", "unverified_connection"),
    ("restricted", "group_restricted"),
    ("grade", "grade_separation"),
    ("one_way", None),
    ("ok", None),
])
def test_survey_import_preserves_road_admission_restrictions(case, reason):
    from desktop.backend.harness_r0.spatial import shortest_walk
    scope, attachment = _building_scope()
    net = s1.demo_scope()["walk_network"]
    edge = net["edges"][0]
    net["edges"] = [edge]
    net["nodes"] = [n for n in net["nodes"] if n["node_ref"] in (edge["to_ref"], edge["from_ref"])]
    edge["allowed_groups"] = ["pedestrian"]
    if case == "missing_edge_level":
        edge.pop("level")
    elif case == "missing_node_level":
        net["nodes"][0].pop("level")
    elif case == "missing_direction":
        edge.pop("bidirectional")
    elif case in ("stitched", "inferred"):
        edge[case] = True
    elif case == "restricted":
        edge["allowed_groups"] = ["staff"]
    elif case == "grade":
        edge["level"] = 1
    elif case == "one_way":
        edge["bidirectional"] = False
    a, b = edge["from_ref"], edge["to_ref"]
    req = dict(start_ref=a, end_ref=b, time="09:00")
    attachment.update(walk_network=net, walk_request=req)
    imported = with_field_data(scope, attachment)["walk_network"]
    result = shortest_walk(imported, a, b, req)
    if reason:
        assert result["distance_m"] is None and result["conditional_distance_m"] is None
        assert result["excluded"] == [{"edge_ref": edge["edge_ref"], "reason_code": reason}]
    else:
        assert result["distance_m"] == pytest.approx(30, abs=0.01)
        reverse = shortest_walk(imported, b, a, req)
        assert (reverse["distance_m"] is None) == (case == "one_way")


def test_solver_zero_is_not_measured_integration_but_gvi_zero_is_valid():
    scope = s1.demo_scope()
    for item in scope["features"]["features"]:
        p = item["properties"]
        if p["kind"] == "road":
            p["r800"] = 0.0
        elif p["kind"] == "gvi":
            p["gvi_pct"] = 0.0
    def screen():
        return s2.run_diagnostic(_run(scope, "street_diagnosis"), scope)

    out = screen()
    assert out["status"] == "insufficient_data" and out["reason_code"] == "MISSING_R800"
    assert out["metrics"]["r800_cutoff"] is None and not out["issues"]
    assert out["metrics"]["measured_road_count"] == 0
    road = next(f for f in scope["features"]["features"] if f["properties"]["feature_ref"] == "road_00")
    road["properties"]["r800"] = 1.0
    mixed = screen()
    assert mixed["issues"] == ["road_00"]
    assert mixed["metrics"]["r800_cutoff"] == 1.0
    assert mixed["metrics"]["measured_road_count"] == 1
    assert mixed["metrics"]["unknown_count"] == 9


@pytest.mark.parametrize("edges,measured", [
    (set(), set()),                                  # islands
    ({(0, 1)}, set()),                               # only two reachable streets
    ({(0, 1), (1, 2), (0, 2)}, set()),             # connected, but MD=1 everywhere
    ({(0, 1), (1, 2)}, {0, 2}),                     # centre MD=1, ends MD=1.5
])
def test_r800_receipts_match_actual_solver_topology(edges, measured):
    import numpy as np
    from src.core.syntax_solver import solve_space_syntax_exact
    # Synthetic topology truth cases, real solver. Segment 01 has no samples,
    # so its reason must still be missing integration rather than missing GVI.
    count = 10
    centroids = np.array([[10.0 * i, 0.0] for i in range(count)])
    result = solve_space_syntax_exact(count, edges, centroids, np.full(count, 10.0))
    values = result["int_r800"]
    assert set(np.flatnonzero(values > 0)) == measured
    scope = s1.demo_scope()
    for item in scope["features"]["features"]:
        props = item["properties"]
        if props["kind"] == "road":
            props["r800"] = float(values[int(props["feature_ref"][-2:])])
        elif props["kind"] == "gvi":
            props["gvi_pct"] = 0.0
    out = s2.run_diagnostic(_run(scope, "street_diagnosis"), scope)
    assert out["metrics"]["measured_road_count"] == len(measured)
    assert set(out["issues"]) == {f"road_{i:02}" for i in measured}
    assert out["reason_code"] == ("OK" if measured else "MISSING_R800")
    assert all(
        f["properties"]["reason_code"] == "MISSING_R800"
        for f in out["features"]["features"] if f["id"] not in out["issues"]
    )
