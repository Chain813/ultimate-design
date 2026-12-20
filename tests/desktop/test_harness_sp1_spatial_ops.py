"""Offline deterministic tests for SP1 human-only spatial_ops library."""
from __future__ import annotations

import pytest

from desktop.backend.harness_sp1.spatial_ops import (
    SP1_OP_REV,
    op_aggregate_stats,
    op_buffer,
    op_clip,
    op_dissolve,
    op_measure,
    op_merge_polygons,
    op_overlay,
    op_spatial_join_nearest,
    op_split_polygon,
    run_spatial_op,
    screen_layer_crs_sanity,
)

BOX_A = {
    "type": "Feature",
    "properties": {"feature_ref": "box_a", "zone": "north", "score": 10.0},
    "geometry": {
        "type": "Polygon",
        "coordinates": [[[104.080, 30.670], [104.082, 30.670], [104.082, 30.672], [104.080, 30.672], [104.080, 30.670]]],
    },
}
BOX_B = {
    "type": "Feature",
    "properties": {"feature_ref": "box_b", "zone": "north", "score": 20.0},
    "geometry": {
        "type": "Polygon",
        "coordinates": [[[104.081, 30.670], [104.083, 30.670], [104.083, 30.672], [104.081, 30.672], [104.081, 30.670]]],
    },
}
BOX_C = {
    "type": "Feature",
    "properties": {"feature_ref": "box_c", "zone": "south"},
    "geometry": {
        "type": "Polygon",
        "coordinates": [[[104.084, 30.670], [104.085, 30.670], [104.085, 30.671], [104.084, 30.671], [104.084, 30.670]]],
    },
}


def test_human_trigger_required_for_all_ops():
    for caller in ("model", "ai", "agent", "", None):
        res = run_spatial_op("measure", {"geometries": [BOX_A]}, triggered_by=caller)  # type: ignore[arg-type]
        assert res["status"] == "blocked"
        assert res["reason_code"] == "HUMAN_TRIGGER_REQUIRED"


def test_measure_supports_wgs84_and_cgcs2000():
    wgs = op_measure([BOX_A], crs="EPSG:4326")
    assert wgs["status"] == "ok"
    assert wgs["operator_rev"] == SP1_OP_REV
    assert wgs["analysis_crs"].startswith("EPSG:326")
    assert wgs["total_area_m2"] > 30_000

    cgcs = op_measure([BOX_A], crs="EPSG:4490")
    assert cgcs["status"] == "ok"
    assert cgcs["analysis_crs"].startswith("EPSG:45")
    # Area agreement within 0.5% between UTM and CGCS2000 3-deg GK
    assert abs(wgs["total_area_m2"] - cgcs["total_area_m2"]) / wgs["total_area_m2"] < 0.005


def test_buffer_clip_overlay_and_dissolve():
    pt = {"type": "Feature", "properties": {"feature_ref": "p1"}, "geometry": {"type": "Point", "coordinates": [104.081, 30.671]}}
    buf = op_buffer([pt], 20.0, crs="EPSG:4326")
    assert buf["status"] == "ok"
    # pi * 20^2 ~ 1256.6 m2
    assert 1200 < buf["total_area_m2"] < 1300
    assert op_buffer([pt], -5.0)["status"] == "blocked"
    assert op_buffer([pt], 5000.0)["status"] == "blocked"

    clipped = op_clip([BOX_B], BOX_A, crs="EPSG:4326")
    assert clipped["status"] == "ok"
    assert abs(clipped["total_area_m2"] - op_measure([BOX_A])["total_area_m2"] / 2.0) / clipped["total_area_m2"] < 0.02

    inter = op_overlay([BOX_A], [BOX_B], how="intersection")
    diff = op_overlay([BOX_A], [BOX_B], how="difference")
    union = op_overlay([BOX_A], [BOX_B], how="union")
    assert inter["status"] == "ok" and diff["status"] == "ok" and union["status"] == "ok"
    assert abs(inter["total_area_m2"] + diff["total_area_m2"] - op_measure([BOX_A])["total_area_m2"]) < 1.0
    assert union["total_area_m2"] > op_measure([BOX_A])["total_area_m2"]

    dis = op_dissolve([BOX_A, BOX_B, BOX_C], by_field="zone")
    assert dis["status"] == "ok"
    assert dis["group_count"] == 2
    by_zone = {f["properties"]["zone"]: f["properties"] for f in dis["features"]["features"]}
    assert by_zone["north"]["source_count"] == 2
    assert by_zone["south"]["source_count"] == 1


def test_spatial_join_nearest_and_aggregate_stats_never_zero_missing():
    pts = [
        {"type": "Feature", "properties": {"feature_ref": "s1", "val": 12.0}, "geometry": {"type": "Point", "coordinates": [104.0805, 30.671]}},
        {"type": "Feature", "properties": {"feature_ref": "s2", "val": None}, "geometry": {"type": "Point", "coordinates": [104.0808, 30.671]}},
        {"type": "Feature", "properties": {"feature_ref": "s3", "val": 8.0}, "geometry": {"type": "Point", "coordinates": [104.095, 30.671]}},
    ]
    joined = op_spatial_join_nearest(pts, [BOX_A, BOX_C], max_distance_m=30.0)
    assert joined["status"] == "ok"
    assert joined["coverage"] == {"total": 3, "matched": 2, "excluded": 1}
    assert joined["excluded"][0] == {"source_ref": "s3", "reason_code": "outside_tolerance"}

    agg = op_aggregate_stats([BOX_A, BOX_C], pts, numeric_field="val")
    assert agg["status"] == "ok"
    z_map = {z["zone_ref"]: z for z in agg["zones"]}
    # BOX_A contains s1 (val=12) and s2 (val=None) -> mean must be 12.0, NOT 6.0!
    assert z_map["box_a"]["feature_count"] == 2
    assert z_map["box_a"]["known_count"] == 1
    assert z_map["box_a"]["missing_count"] == 1
    assert z_map["box_a"]["mean"] == 12.0
    # BOX_C contains 0 points -> stats must be None, NOT 0!
    assert z_map["box_c"]["feature_count"] == 0
    assert z_map["box_c"]["mean"] is None
    assert z_map["box_c"]["sum"] is None


def test_split_and_merge_polygons_preserve_area():
    blade = {"type": "LineString", "coordinates": [[104.081, 30.669], [104.081, 30.673]]}
    split_res = op_split_polygon(BOX_A, blade)
    assert split_res["status"] == "ok"
    assert split_res["part_count"] == 2
    assert split_res["area_delta_m2"] < 0.01

    merged = op_merge_polygons(split_res["features"]["features"])
    assert merged["status"] == "ok"
    assert abs(merged["merged_area_m2"] - split_res["before_area_m2"]) < 0.05

    miss_blade = {"type": "LineString", "coordinates": [[104.090, 30.669], [104.090, 30.673]]}
    assert op_split_polygon(BOX_A, miss_blade)["status"] == "blocked"


def test_crs_sanity_catches_axis_swap_and_out_of_range_and_offset_alert():
    swapped = [{"geometry": {"type": "Point", "coordinates": [30.67, 104.08]}}]
    s_res = screen_layer_crs_sanity(swapped, crs="EPSG:4326")
    assert s_res["status"] == "blocked"
    assert "SUSPECTED_AXIS_SWAP" in s_res["issues"]

    oob = [{"geometry": {"type": "Point", "coordinates": [450000.0, 3390000.0]}}]
    o_res = screen_layer_crs_sanity(oob, crs="EPSG:4326")
    assert o_res["status"] == "blocked"
    assert "COORDINATES_OUT_OF_GEOGRAPHIC_RANGE" in o_res["issues"]

    # Control-point consistent ~500m shift triggers blocked suspected_offset
    pairs = [
        {"sample": {"type": "Point", "coordinates": [104.085, 30.670]}, "reference": {"type": "Point", "coordinates": [104.080, 30.670]}, "evidence_ref": "cp1"},
        {"sample": {"type": "Point", "coordinates": [104.085, 30.675]}, "reference": {"type": "Point", "coordinates": [104.080, 30.675]}, "evidence_ref": "cp2"},
        {"sample": {"type": "Point", "coordinates": [104.090, 30.675]}, "reference": {"type": "Point", "coordinates": [104.085, 30.675]}, "evidence_ref": "cp3"},
    ]
    off = run_spatial_op("check_offset", {"control_pairs": pairs, "crs": "EPSG:4326"}, triggered_by="human")
    assert off["status"] == "blocked"
    assert off["reason_code"] == "suspected_offset"
