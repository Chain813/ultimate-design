"""Layer switches affect pixels, never the underlying selection, camera or paid-render guard."""
from copy import deepcopy
from hashlib import sha256
import math
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from src.core import spatial_engine_v2
from src.engines.white_model_renderer import render_project_white_model, render_scene_white_model, scene_geometry_sha256


ON = dict(boundary=True, buildings=True, roads=True, water=True)
MODES = ("white_model", "plan_white", "canny")


def _scene():
    lon, lat = 104.07, 30.66
    mx, my = 111319.49 * math.cos(math.radians(lat)), 111132.95

    def pt(x, y):
        return lon + x / mx, lat + y / my

    def rect(x, y, w, h):
        return [pt(x - w, y - h), pt(x + w, y - h), pt(x + w, y + h), pt(x - w, y + h)]

    return {
        "project_id": "test", "scope": "plot", "include_osm_context": True,
        "source": dict(boundary="boundary", buildings="fused_mvt_buildings", roads="roads", water="water"),
        "focus_bbox": [*pt(-80, -60), *pt(80, 60)], "boundary_bbox": [*pt(-115, -84), *pt(115, 84)],
        "boundary_rings": [rect(0, 0, 115, 84)], "plots": [],
        "selected_plot": {"plot_id": "A", "name": "Test", "rings": [rect(0, 0, 80, 60)]},
        "buildings": [{"building_id": str(x), "height_m": 14, "floors": 4, "centroid": pt(x, 0),
                       "footprint": rect(x, 0, 9, 7)} for x in (0, 220)],
        "roads": [{"level": 2, "lines": [[pt(-140, -35), pt(140, -35)]]}],
        "water": [{"rings": [rect(-60, 36, 22, 13)]}],
    }


def _png(tmp_path, scene, mode, mask=None, outline=False):
    dest = tmp_path / "layers.png"
    kw = {} if mask is None else {"layer_overrides": mask}
    meta = render_scene_white_model(scene, dest, mode=mode, view_preset="overview_south", width=1024,
                                    height=576, draw_selection_outline=outline, **kw)
    with Image.open(dest) as image:
        return meta, np.asarray(image, dtype=np.int16), sha256(dest.read_bytes()).hexdigest()


@pytest.mark.parametrize("mode", MODES)
def test_masks_have_real_pixels_and_constant_projection(tmp_path, mode):
    scene = _scene()
    saved = deepcopy(scene)
    old, _, legacy_png = _png(tmp_path, scene, mode)
    meta, full, png = _png(tmp_path, scene, mode, ON)
    assert png == legacy_png and meta["frame_expansion"] == old["frame_expansion"] > 1
    assert meta["available"] == ON and meta["source"] == scene["source"]
    assert meta["supported"] == meta["effective"] == dict(ON, water=mode != "canny")
    assert "geometry_sha256" not in old
    assert len(meta["geometry_sha256"]) == 64
    assert meta["geometry_sha256"] == scene_geometry_sha256(scene)
    for layer in ON:
        mask = {**ON, layer: False}
        result, pixels, digest = _png(tmp_path, scene, mode, mask)
        assert result["effective"] == {**meta["supported"], layer: False}
        for key in ("frame_expansion", "focus_bbox", "boundary_bbox", "render_bbox", "geometry_sha256",
                    "available", "source", "supported", "queried_buildings_count"):
            assert result[key] == meta[key]
        delta = np.max(np.abs(pixels - full), axis=2)
        if mode == "canny" and layer == "water":
            assert digest == png and not np.any(delta)
        else:
            assert digest != png and np.count_nonzero(delta > 10) > 100
        assert result["buildings_count"] == (0 if layer == "buildings" else 2)
        assert result["focused_buildings_count"] == (0 if layer == "buildings" else 1)
    off = dict.fromkeys(ON, False)
    _, blank, _ = _png(tmp_path, scene, mode, off)
    assert np.all(blank == blank[0, 0])  # no orphan shadows
    _, selected, _ = _png(tmp_path, scene, mode, off, outline=True)
    assert np.any(selected != blank)  # plot selection is separate from the study boundary
    assert _png(tmp_path, scene, mode, ON)[2] == png
    assert scene == saved


def test_geometry_identity_covers_hidden_and_subpixel_changes(tmp_path):
    scene = _scene()
    mask = dict(ON, water=False)
    first, _, png = _png(tmp_path, scene, "white_model", mask)
    reordered = dict(reversed(list(scene.items())))
    assert _png(tmp_path, reordered, "white_model", mask)[0]["geometry_sha256"] == first["geometry_sha256"]
    scene["water"][0]["rings"][0][0] = scene["water"][0]["rings"][0][1]
    hidden, _, hidden_png = _png(tmp_path, scene, "white_model", mask)
    assert hidden_png == png and hidden["geometry_sha256"] != first["geometry_sha256"]
    scene["focus_bbox"][0] += 1e-11
    moved = _png(tmp_path, scene, "white_model", mask)[0]
    assert moved["focus_bbox"] == hidden["focus_bbox"] and moved["geometry_sha256"] != hidden["geometry_sha256"]
    scene["water"] = []
    scene["source"]["water"] = None
    missing, _, _ = _png(tmp_path, scene, "plan_white", ON)
    assert missing["supported"]["water"] and not missing["available"]["water"]
    assert missing["source"]["water"] is None and not missing["effective"]["water"]


@pytest.mark.parametrize("mask", [dict(ON, water="false"), dict(ON, roads=1), dict(ON, extra=True), {"roads": False}])
def test_masks_require_exactly_four_booleans(tmp_path, mask):
    with pytest.raises(ValueError):
        _png(tmp_path, _scene(), "white_model", mask)


@pytest.mark.parametrize("mode", MODES)
def test_only_explicit_free_hide_building_preview_can_be_empty(tmp_path, monkeypatch, mode):
    scene = _scene()
    seen = []

    def query(**kwargs):
        seen.append(kwargs.get("include_osm_context", True))
        return scene

    engine = SimpleNamespace(get_active_project_id=lambda: "test", get_white_model_scene=query)
    monkeypatch.setattr(spatial_engine_v2, "get_spatial_engine_v2", lambda: engine)

    def render(**kwargs):
        return render_project_white_model(
            tmp_path / "layers.png", project_id="test", scope="plot", plot_id="A", plot_name="Test",
            bbox=None, mode=mode, view_preset="overview_south", width=1024, height=576, **kwargs,
        )

    hidden = dict(ON, buildings=False)
    scene["include_osm_context"] = False
    scene["source"]["buildings"] = "buildings"
    blank = render(layer_overrides=hidden, preview_only=True, include_osm_context=False)
    assert seen == [False] and blank["buildings_count"] == 0 and blank["queried_buildings_count"] == 2
    assert not blank["effective"]["buildings"] and blank["available"]["buildings"]
    with pytest.raises(ValueError):
        render(layer_overrides=hidden)
    with pytest.raises(ValueError):
        render(layer_overrides=hidden, preview_only="true")
    with pytest.raises(ValueError):
        render(layer_overrides=ON, include_osm_context="false")
    scene["include_osm_context"] = True
    preview = render(layer_overrides=ON, preview_only=True)
    assert preview == render(layer_overrides=ON)
    assert preview["geometry_sha256"] != blank["geometry_sha256"]
    # A present but completely offscreen building still fails the regular preview gate.
    for bld in scene["buildings"]:
        bld["footprint"] = [(x + .1, y) for x, y in bld["footprint"]]
    with pytest.raises(ValueError):
        render(layer_overrides=ON, preview_only=True)
    scene["buildings"] = []
    for kwargs in ({}, {"layer_overrides": ON}, {"layer_overrides": ON, "preview_only": True}):
        with pytest.raises(ValueError):
            render(**kwargs)
    assert not render(layer_overrides=hidden, preview_only=True)["available"]["buildings"]
    scene["project_id"] = "other"
    with pytest.raises(ValueError):
        render(layer_overrides=hidden, preview_only=True)
