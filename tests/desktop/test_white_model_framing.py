"""Stage 15: projection, not SQL padding, determines which buildings are on the PNG."""
import math
from copy import deepcopy

import numpy as np
import pytest
from PIL import Image

from src.engines.white_model_renderer import render_scene_white_model


def _block(key, x, y, dx, dy, h):
    return {
        "building_id": key, "centroid": (x, y), "height_m": h, "floors": 5,
        "footprint": [(x - dx, y - dy), (x + dx, y - dy), (x + dx, y + dy), (x - dx, y + dy)],
    }


def _grid(scope):
    # 8 columns x 6 rows; the first and last rows are just beyond the study boundary.
    boundary = [125.348, 43.8985, 125.352, 43.9015]
    focus = {
        "all": boundary,
        "plot": [125.350325, 43.89935, 125.351675, 43.90065],
        "bbox": [125.350155, 43.89925, 125.351845, 43.90075],
    }[scope]
    xs = [125.3477, 125.34845, 125.349, 125.34955, 125.35045, 125.351, 125.35155, 125.3523]
    ys = [43.8982, 43.899, 43.8996, 43.9004, 43.901, 43.9018]
    # The plot/box SQL query intersects the right six columns.
    blocks = [_block(f"{i}:{j}", x, y, .00013, .00009, 12 + 7 * ((i + j) % 4))
              for i, x in enumerate(xs) for j, y in enumerate(ys) if scope == "all" or i >= 2]
    return {"scope": scope, "focus_bbox": focus, "boundary_bbox": boundary, "buildings": blocks}


def _render(tmp_path, scene, mode, view="overview_south", size=(1024, 576)):
    path = tmp_path / "frame.png"
    meta = render_scene_white_model(scene, path, mode=mode, view_preset=view, width=size[0], height=size[1])
    with Image.open(path) as image:
        assert image.format == "PNG" and image.size == size
        return meta, np.asarray(image, dtype=np.int16)


@pytest.mark.parametrize("scope", ["all", "plot", "bbox"])
@pytest.mark.parametrize("size", [(1200, 900), (2048, 1152)])
def test_plan_extent_matches_every_roof_and_preserves_geography(tmp_path, scope, size):
    scene = _grid(scope)
    saved = deepcopy(scene)
    meta, rgb = _render(tmp_path, scene, "plan_white", size=size)
    assert scene == saved
    assert meta["focus_bbox"] == pytest.approx(scene["focus_bbox"])
    assert meta["boundary_bbox"] == pytest.approx(scene["boundary_bbox"])
    assert meta["buildings_count"] == len(scene["buildings"])
    x0, y0, x1, y1 = meta["render_bbox"]
    for block in scene["buildings"]:
        lon, lat = block["centroid"]
        x = round(size[0] * (lon - x0) / (x1 - x0))
        y = round(size[1] * (y1 - lat) / (y1 - y0))
        assert 0 < x < size[0] and 0 < y < size[1]
        assert not np.array_equal(rgb[y, x], rgb[0, 0])


@pytest.mark.parametrize("mode", ["white_model", "canny"])
@pytest.mark.parametrize("scope,view", [
    ("all", "overview_south"), ("plot", "custom_az-35_p38"),
    ("plot", "custom_az25_p47"), ("bbox", "custom_az25_p47"),
])
def test_dragged_camera_fits_context_without_cutting_roofs_or_bases(tmp_path, mode, scope, view):
    scene = _grid(scope)
    meta, rgb = _render(tmp_path, scene, mode, view, size=(2048, 1152))
    assert meta["buildings_count"] == len(scene["buildings"])
    assert meta["focused_buildings_count"] == (48 if scope == "all" else 6)
    # No roads, outlines or water in this isolated render: any edge ink belongs to a building.
    y, x = np.nonzero(np.max(np.abs(rgb - rgb[0, 0]), axis=2) > 10)
    assert min(x.min(), y.min(), rgb.shape[1] - 1 - x.max(), rgb.shape[0] - 1 - y.max()) >= 5


@pytest.mark.parametrize("mode", ["white_model", "plan_white", "canny"])
def test_empty_plot_with_eastern_neighbor_has_real_pixels_and_ignores_outliers(tmp_path, mode):
    lon, lat = 104.07, 30.66
    mx, my = 111319.49 * math.cos(math.radians(lat)), 111132.95
    scene = {
        "scope": "plot", "focus_bbox": [lon - 80 / mx, lat - 60 / my, lon + 80 / mx, lat + 60 / my],
        "boundary_bbox": [lon - 165 / mx, lat - 110 / my, lon + 165 / mx, lat + 110 / my],
    }
    near = _block(1, lon + 220 / mx, lat, 9 / mx, 7 / my, 14)
    far = _block(2, lon + 4000 / mx, lat, 9 / mx, 7 / my, 14)
    _, blank = _render(tmp_path, scene, mode)
    meta, rgb = _render(tmp_path, dict(scene, buildings=[near]), mode)
    assert meta["buildings_count"] == 1 and meta["focused_buildings_count"] == 0
    y, x = np.nonzero(np.max(np.abs(rgb - blank), axis=2) > 10)
    assert len(y) > 100 and x.min() > 800 and x.max() < 1020
    both, with_far = _render(tmp_path, dict(scene, buildings=[near, far]), mode)
    assert np.array_equal(with_far, rgb)
    assert both["queried_buildings_count"] == 2 and both["buildings_count"] == 1
    empty, far_only = _render(tmp_path, dict(scene, buildings=[far]), mode)
    assert not empty["buildings_count"] and np.array_equal(far_only, blank)
    # A long footprint touches the query at +211 m but is wholly beyond the bounded frame.
    long_block = _block(3, lon + 380 / mx, lat, 169 / mx, 7 / my, 14)
    offscreen, image = _render(tmp_path, dict(scene, buildings=[long_block]), mode)
    assert not offscreen["buildings_count"] and np.array_equal(image, blank)


def test_counts_follow_visible_building_ids_not_submitted_polygons(tmp_path):
    scene = _grid("all")
    a, b = scene["buildings"][14:16]
    # One building fully covered by a second building that has two footprint parts.
    scene["buildings"] = [dict(a, building_id="hidden"), dict(a, building_id="shown"), dict(b, building_id="shown")]
    meta, _ = _render(tmp_path, scene, "plan_white")
    assert meta["buildings_count"] == meta["focused_buildings_count"] == 1
    assert meta["queried_buildings_count"] == 2


def test_more_than_255_distinct_buildings_do_not_share_an_id(tmp_path):
    scene = _grid("all")
    scene["buildings"] = [_block(i, 125.3481 + (i % 20) * .00019, 43.8986 + (i // 20) * .0002,
                                 .00004, .00005, 14) for i in range(280)]
    meta, _ = _render(tmp_path, scene, "plan_white")
    assert meta["buildings_count"] == meta["queried_buildings_count"] == 280


def test_low_pitch_does_not_count_completely_hidden_towers(tmp_path):
    scene = _grid("plot")
    meta, _ = _render(tmp_path, scene, "white_model", "custom_az0_p15")
    assert 0 < meta["buildings_count"] < len(scene["buildings"])
    assert 0 < meta["focused_buildings_count"] < 6
