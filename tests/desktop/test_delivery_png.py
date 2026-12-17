"""Offline readback of real PNG bytes; no display or provider needed."""
from io import BytesIO
import json

import pytest
from PIL import Image
from pyproj import Transformer
from shapely.geometry import LineString, box, mapping
from shapely.ops import transform

from desktop.backend.harness_r0.exports import encode_export


def test_diagnostic_png_uses_metric_geometry_and_distinct_survey_states():
    # At 60 degrees, a 100 m square plotted in angular coordinates is ~2:1, not 1:1.
    xy = Transformer.from_crs("EPSG:32633", "EPSG:4326", always_xy=True)
    x, y = 500_000, 6_650_000

    def geo(g):
        return mapping(transform(xy.transform, g))

    boundary = geo(box(x, y, x+100, y+100))
    rows = [{"type": "Feature", "geometry": geo(LineString([(x+10, y+dy), (x+90, y+dy)])),
             "properties": {"priority": priority, "status": status}}
            for dy, priority, status in [(20, False, "insufficient_data"), (50, False, "ok"), (80, True, "ok")]]
    receipt = {"snapshot_ref": "s", "scope_ref": "r", "artifact_ref": "a", "metrics": {"analysis_crs": "EPSG:32633"}}
    payload, mime, _ = encode_export("png", receipt, {"D": {"type": "FeatureCollection", "features": rows}},
                                     boundary, "manual")
    im = Image.open(BytesIO(payload))
    im.load()
    assert mime == "image/png" and im.size == (920, 745)
    assert json.loads(im.info["Harness"])["artifact_ref"] == "a"
    for dy, rgb in [(20, (202,112,0)), (50, (82,116,153)), (80, (209,66,52))]:
        assert im.getpixel((460, int(402+(50-dy)*5.8))) == rgb
    # Verify both projected extents against the known metric square, not just the legend.
    assert im.getpixel((170,402)) == (100,116,139)
    assert im.getpixel((460,112)) == (100,116,139)


def test_png_draws_context_crossing_utm_belt_without_reinterpreting_street_evidence():
    # Streets lie east of 120E (UTM51), but their study outline spans both
    # belts and its centroid lies just west of 120E (UTM50).
    boundary = mapping(box(119.969, 31.539, 120.012, 31.551))
    road = mapping(LineString([(120.001, 31.54), (120.011, 31.55)]))
    rows = [{"type": "Feature", "geometry": road, "properties": {"status": "ok", "priority": True}}]
    receipt = {"snapshot_ref": "s", "scope_ref": "r", "artifact_ref": "a", "metrics": {"analysis_crs": "EPSG:32651"}}
    blob, _, _ = encode_export("png", receipt, {"D": {"type": "FeatureCollection", "features": rows}},
                               boundary, "manual")
    with Image.open(BytesIO(blob)) as image:
        # Outline spans the viewport; the street stays on its eastern side.
        assert (100, 116, 139) in set(image.crop((40, 230, 90, 550)).getdata())
        assert (209, 66, 52) in set(image.crop((640, 230, 880, 550)).getdata())
        assert (209, 66, 52) not in set(image.crop((0, 230, 460, 550)).getdata())


def test_png_and_s2_allow_the_same_small_cross_belt_streets_only():
    from desktop.backend.harness_r0.spatial import spatial_join_nearest

    lines = [mapping(LineString([(x, 31.54), (x, 31.55)])) for x in (119.998, 120.002)]
    joined = spatial_join_nearest([{"point_ref": "gvi", "geometry": {"type": "Point", "coordinates": [120.002, 31.545]}}],
                                  [{"road_ref": str(i), "geometry": g} for i, g in enumerate(lines)], "EPSG:4326")
    assert joined["status"] == "ok" and joined["analysis_crs"] == "EPSG:32650"
    rows = [{"type": "Feature", "geometry": line, "properties": {"status": "ok"}} for line in lines]
    data = {"D": {"type": "FeatureCollection", "features": rows}}
    receipt = {"snapshot_ref": "s", "scope_ref": "r", "artifact_ref": "a", "metrics": joined}
    scope = mapping(box(119.996, 31.539, 120.005, 31.551))
    blob, _, _ = encode_export("png", receipt, data, scope, "manual")
    with Image.open(BytesIO(blob)) as image:
        assert (82, 116, 153) in set(image.crop((0, 120, 460, 670)).getdata())
        assert (82, 116, 153) in set(image.crop((460, 120, 920, 670)).getdata())
    with pytest.raises(ValueError, match="outside_crs_area"):
        encode_export("png", receipt, data, mapping(box(119.999, 31.539, 120.25, 31.551)), "manual")
    with pytest.raises(ValueError, match="projection"):
        encode_export("png", {**receipt, "metrics": {"analysis_crs": "EPSG:32651"}}, data, scope, "manual")
