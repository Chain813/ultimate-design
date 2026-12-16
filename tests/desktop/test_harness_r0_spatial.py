"""Analytic local fixtures. No user data, paid endpoints, network or writable database."""
from copy import deepcopy
import json

import pytest
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, MultiLineString, MultiPolygon, box, mapping, shape
from shapely.ops import transform

from desktop.backend.harness_r0.spatial import (
    check_layer_offset, is_open_at, shortest_walk, spatial_join_nearest, union_area, validate_geometry,
)

CRS = "EPSG:32651"
X, Y = 684000, 4854000


def pt(x, y):
    return mapping(Point(X + x, Y + y))


def segment(*coords):
    return mapping(LineString([(X + x, Y + y) for x, y in coords]))


def rect(x1, y1, x2, y2):
    return mapping(box(X + x1, Y + y1, X + x2, Y + y2))


def edge(ref, a, b, geom, **kwargs):
    # Wrong imported length is deliberate. Operator must recalculate, not echo.
    return dict(edge_ref=ref, from_ref=a, to_ref=b, level=0, bidirectional=True, geometry=geom,
                access_status="verified", evidence_refs=["survey:" + ref], open_conditions="always",
                length_m=990001) | kwargs


@pytest.fixture
def site():
    """2 m between origin/destination. Bypass goes 4 m north, 2 m east, 4 m south."""
    return {
        "crs": CRS, "network_rev": "market-synthetic-1",
        "nodes": [{"node_ref": uid, "level": 0, "geometry": pt(x, y)}
                  for uid, x, y in (("A", 0, 0), ("B", 2, 0), ("C", 0, 4), ("D", 2, 4))],
        "edges": [edge("ab", "A", "B", segment((0, 0), (2, 0))),
                  edge("ac", "A", "C", segment((0, 0), (0, 4))),
                  edge("cd", "C", "D", segment((0, 4), (2, 4))),
                  edge("db", "D", "B", segment((2, 4), (2, 0)))],
    }


def walk(site, **profile):
    result = shortest_walk(site, "A", "B", {"time": "09:00"} | profile)
    json.dumps(result, allow_nan=False)
    return result


def test_physical_wall_and_no_mutation(site):
    site["barriers"] = [segment((1, -1), (1, 3))]
    source = deepcopy(site)
    result = walk(site)
    assert site == source
    assert result["distance_m"] == 10
    assert result["conditional_distance_m"] is None
    assert result["node_refs"] == ["A", "C", "D", "B"]
    assert result["edge_refs"] == ["ac", "cd", "db"]
    assert result["excluded"] == [{"edge_ref": "ab", "reason_code": "barrier"}]
    assert result["evidence_refs"] == ["survey:ac", "survey:cd", "survey:db"]
    assert result["verified_edge_count"] == 3
    assert shape(result["geometry"]).length == 10
    assert result["analysis_crs"] == CRS and result["unit"] == "m"
    site["edges"].reverse()
    assert walk(site) == result


@pytest.mark.parametrize(("attrs", "reason"), [
    ({"level": 1}, "grade_separation"),
    ({"evidence_refs": []}, "missing_evidence"),
    ({"allowed_groups": ["staff"]}, "group_restricted"),
    ({"open_conditions": None}, "hours_unknown"),
    ({"open_conditions": ["09:77-20:30"]}, "hours_unknown"),
    ({"bidirectional": "false"}, "direction_unknown"),
    ({"access_status": "private"}, "access_blocked"),
    ({"geometry": segment((0, 0), (2.2, 0))}, "endpoint_mismatch"),
    ({"stitched": True}, "unverified_connection"),
    ({"inferred": True}, "unverified_connection"),
])
def test_unsafe_link_kept_off_trusted_graph(site, attrs, reason):
    site["edges"][0].update(attrs)
    result = walk(site)
    assert result["distance_m"] == 10
    assert result["conditional_distance_m"] is None
    assert result["excluded"][0]["reason_code"] == reason


def test_crossing_without_node_is_not_a_junction(site):
    # Two crossing grade-separated lines without a connecting ramp.
    site["nodes"] = [{"node_ref": k, "level": level, "geometry": pt(x, y)}
                     for k, level, x, y in (("A", 0, 0, 0), ("C", 0, 2, 0),
                                            ("D", 1, 1, -1), ("B", 1, 1, 1))]
    site["edges"] = [edge("ac", "A", "C", segment((0, 0), (2, 0))),
                     edge("db", "D", "B", segment((1, -1), (1, 1)), level=1)]
    assert walk(site)["distance_m"] is None
    assert walk(site)["status"] == "insufficient_data"


def test_short_but_unverified_cross_source_link(site):
    site["edges"] = []
    assert walk(site)["distance_m"] is None  # never synthesize a 2m connector
    site["edges"] = [edge("ab", "A", "B", segment((0, 0), (2, 0)), access_status="unverified")]
    assert walk(site)["distance_m"] is None
    assert walk(site)["conditional_distance_m"] == 2
    assert walk(site)["conditional_edge_refs"] == ["ab"]


def test_no_formal_gain_from_proposal(site):
    site["edges"][0]["access_status"] = "proposed"
    result = walk(site)
    assert result["distance_m"] == 10 and result["conditional_distance_m"] == 2
    assert "survey:ab" not in result["evidence_refs"]


@pytest.mark.parametrize(("interval", "clock", "expected"), [
    ("09:00-17:00", "09:00", 2), ("09:00-17:00", "17:00", 10),
    ("09:00-17:00", "23:15", 10), ("17:00-01:00", "00:59", 2),
    ("17:00-01:00", "01:00", 10), ("00:00-24:00", "23:59", 2),
])
def test_local_gate_hours(site, interval, clock, expected):
    site["edges"][0]["open_conditions"] = [interval]
    assert walk(site, time=clock)["distance_m"] == expected


def test_one_way_and_real_length_not_chord(site):
    site["edges"][0].update(bidirectional=False, geometry=segment((0, 0), (1, 1), (2, 0)))
    assert walk(site)["distance_m"] == pytest.approx(2 * 2**0.5)
    back = shortest_walk(site, "B", "A", {})
    assert back["distance_m"] == 10
    assert list(shape(back["geometry"]).coords)[0] == (X + 2, Y)


def test_identity_requires_unique_ref(site):
    assert shortest_walk(site, "A", "A", {})["distance_m"] == 0
    site["nodes"].append(site["nodes"][0])
    assert walk(site)["status"] == "insufficient_data"
    assert walk(site)["distance_m"] is None


def test_missing_edge_endpoint(site):
    site["edges"][0]["from_ref"] = "unknown"
    assert walk(site)["distance_m"] == 10
    assert shortest_walk(site, "A", "unknown", {})["distance_m"] is None
    site["edges"].append(site["edges"][1])
    assert walk(site)["reason_code"] == "invalid_or_duplicate_edge"


def test_wgs84_reprojection_uses_real_length(site):
    frame = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
    for item in site["nodes"] + site["edges"]:
        item["geometry"] = mapping(transform(frame.transform, shape(item["geometry"])))
    site["crs"] = "OGC:CRS84"
    result = walk(site)
    assert result["analysis_crs"] == CRS
    assert result["distance_m"] == pytest.approx(2, abs=0.001)


@pytest.mark.parametrize("crs", ["EPSG:4326", "OGC:CRS84", "EPSG:3857", "EPSG:4490", "EPSG:4551", "EPSG:4510"])
def test_changchun_metric_crs_and_gk_belts(crs):
    # 3-degree CM 126 and 6-degree CM 123 CGCS2000, plus WGS84/WebMercator.
    source = "EPSG:4551" if crs in ("EPSG:4490", "EPSG:4551") else "EPSG:4510" if crs == "EPSG:4510" else CRS
    source_geo = "EPSG:4490" if source != CRS else "EPSG:4326"
    x, y = Transformer.from_crs(source_geo, source, always_xy=True).transform(125.3, 43.9)
    local = box(x, y, x + 3, y + 4)
    geom = mapping(transform(Transformer.from_crs(source, crs, always_xy=True).transform, local))
    result = union_area([geom], crs)
    assert result["analysis_crs"] == source
    assert result["area_m2"] == pytest.approx(12, abs=0.001)


def test_redline_holes_multipart_and_strict_touch():
    ring = Polygon(shape(rect(0, 0, 10, 10)).exterior, [shape(rect(4, 4, 6, 6)).exterior])
    scope = mapping(MultiPolygon([ring, shape(rect(12, 0, 15, 3))]))
    assert union_area([scope], CRS)["area_m2"] == 105
    assert validate_geometry(pt(5, 5), scope, [], CRS)["reason_code"] == "outside_scope"
    assert validate_geometry(pt(14, 1), scope, [], CRS)["status"] == "ok"
    assert validate_geometry(rect(-1, 1, 2, 2), scope, [], CRS)["status"] == "blocked"
    assert validate_geometry(rect(0, 0, 2, 2), scope, [rect(2, 2, 3, 3)], CRS)["reason_code"] == "locked_conflict"
    assert validate_geometry(rect(0, 0, 2, 2), scope, [], CRS)["status"] == "ok"


def test_corridor_uses_full_width_not_just_centerline():
    scope = rect(0, 0, 10, 10)
    line = segment((0, 1), (10, 1))
    result = validate_geometry(line, scope, [], CRS, width_m=2)
    assert result["status"] == "ok" and result["area_m2"] == 20
    assert validate_geometry(line, scope, [], CRS, width_m=2.1)["reason_code"] == "outside_scope"
    assert validate_geometry(line, scope, [rect(2, 1.9, 3, 3)], CRS, width_m=2)["status"] == "blocked"


def test_union_deduplicates_and_invalid_polygons_not_repaired():
    assert union_area([rect(0, 0, 5, 5), rect(2, 0, 7, 5)], CRS)["area_m2"] == 35
    bad = {"type": "Polygon", "coordinates": [[[1, 1], [2, 1], [2, 2], [1, 2]]]}
    for geom in (bad, {"type": "Polygon", "coordinates": [[[1, 1], [2, 2], [1, 2], [2, 1], [1, 1]]]}):
        assert union_area([geom], CRS)["area_m2"] is None
    assert union_area([], CRS)["area_m2"] is None


@pytest.mark.parametrize("crs", [None, "GCJ-02", "BD-09", "EPSG:4551", "EPSG:4326", "EPSG:2227", ""])
def test_bad_crs_does_not_emit_metric_values(crs):
    result = union_area([rect(0, 0, 1, 1)], crs)
    assert result["status"] == "insufficient_data"
    assert result["area_m2"] is None


def test_unique_sample_or_ambiguous_outside_invalid():
    roads = [{"road_ref": "R1", "geometry": segment((1, 0), (11, 0))},
             {"road_ref": "R2", "geometry": mapping(MultiLineString([
                 shape(segment((1, 4), (11, 4))), shape(segment((1, 8), (11, 8)))]))}]
    samples = [{"point_ref": k, "geometry": pt(5, y)}
               for k, y in [("P0", 1), ("P1", 2), ("P2", 2.004), ("P3", 9), ("P4", 24)]]
    samples.append({"point_ref": "bad", "geometry": {}})
    result = spatial_join_nearest(samples, roads, CRS, max_distance_m=2)
    assert result["matched"] == [{"point_ref": "P0", "road_ref": "R1", "distance_m": 1.0},
                                 {"point_ref": "P3", "road_ref": "R2", "distance_m": 1.0}]
    assert [e["reason_code"] for e in result["excluded"]] == ["ambiguous", "ambiguous", "outside_tolerance", "invalid_geometry"]
    assert result["coverage"] == {"total": 6, "matched": 2, "excluded": 4}
    assert spatial_join_nearest(samples, list(reversed(roads)), CRS) == spatial_join_nearest(samples, roads, CRS)
    assert spatial_join_nearest(samples, roads + [roads[0]], CRS)["status"] == "insufficient_data"


def test_public_hours_utility():
    assert is_open_at(["22:30-06:00"], "23:00") is True
    assert is_open_at(["22:30-06:00"], "15:00") is False
    assert is_open_at("always", "tomorrow") is None
    assert is_open_at(None, "14:00") is None


def test_explicit_offset_screen_issues_no_coordinates_or_corrections(site):
    controls = [{"evidence_ref": f"field:{i}", "sample": pt(i + 304, 207), "reference": pt(i, 10)}
                for i in (10, 20, 30)]
    assert check_layer_offset(controls[:2], CRS)["status"] == "insufficient_data"
    result = check_layer_offset(controls, CRS)
    assert result["status"] == "blocked" and result["reason_code"] == "suspected_offset"
    assert result["median_shift_m"] == pytest.approx((304**2 + 197**2)**0.5)
    site["offset_status"] = result["status"]
    assert walk(site)["distance_m"] is None
    controls[0]["sample"] = pt(12, 7)
    assert check_layer_offset(controls, CRS)["status"] == "insufficient_data"
    for pair in controls:
        pair["sample"] = pair["reference"]
    assert check_layer_offset(controls, CRS)["status"] == "ok"
