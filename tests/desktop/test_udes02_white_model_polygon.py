"""UDES-02 regression suite: true polygon parcel counts, cross-boundary buildings,
redline overlay projection (2D & 3D), bounded context, and camera rotation invariance."""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from secrets import token_hex
from types import SimpleNamespace
from unittest.mock import Mock

import duckdb
import numpy as np
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from desktop.backend.deps import verify_session_token
from desktop.backend.routers import detail_aigc as api, project_layers
from src.core import spatial_engine_v2 as spatial
from src.core.runtime_adapter import bind_project
from src.engines.white_model_renderer import render_scene_white_model


def _make_engine_db(tmp_path: Path):
    db = duckdb.connect(":memory:", config={"autoinstall_known_extensions": "false"})
    db.execute("LOAD spatial")
    eng = spatial.SpatialEngineV2.__new__(spatial.SpatialEngineV2)
    eng._get_connection = lambda _: db
    eng.ensure_project_initialized = lambda _: None
    eng._get_project_lock = lambda _: nullcontext()
    eng._ensure_empty_schema(db, tmp_path)
    return eng, db


# Five distinct irregular polygons (L-shape, U-shape, rotated diamond, concave crescent, polygon with hole)
IRREGULAR_POLYGONS = [
    pytest.param(
        "L_shape",
        "POLYGON ((125.300 43.800, 125.310 43.800, 125.310 43.804, 125.304 43.804, 125.304 43.810, 125.300 43.810, 125.300 43.800))",
        [125.300, 43.800, 125.310, 43.810],
        # (bldg_id, min_lon, min_lat, max_lon, max_lat, expected_role)
        [
            (1, 125.301, 43.801, 125.302, 43.802),      # inside
            (2, 125.301, 43.806, 125.302, 43.807),      # inside
            (3, 125.3038, 43.805, 125.3052, 43.806),    # straddles edge, centroid outside (125.3045)
            (4, 125.306, 43.806, 125.307, 43.807),      # in empty notch (inside bbox, outside polygon!)
            (5, 125.308, 43.808, 125.309, 43.809),      # in empty notch
        ],
        3,  # expected intersecting_count
        2,  # expected centroid_inside_count
        id="L-shape",
    ),
    pytest.param(
        "U_shape",
        "POLYGON ((125.300 43.800, 125.310 43.800, 125.310 43.810, 125.307 43.810, 125.307 43.803, 125.303 43.803, 125.303 43.810, 125.300 43.810, 125.300 43.800))",
        [125.300, 43.800, 125.310, 43.810],
        [
            (1, 125.301, 43.805, 125.302, 43.806),      # left arm (inside)
            (2, 125.308, 43.805, 125.309, 43.806),      # right arm (inside)
            (3, 125.304, 43.801, 125.306, 43.802),      # bottom bar (inside)
            (4, 125.3045, 43.8025, 125.3055, 43.8045),  # straddles inner edge, centroid outside (43.8035)
            (5, 125.304, 43.806, 125.306, 43.808),      # courtyard void (inside bbox, outside polygon!)
            (6, 125.3045, 43.8085, 125.3055, 43.8095),  # courtyard void
        ],
        4,
        3,
        id="U-shape",
    ),
    pytest.param(
        "diamond",
        "POLYGON ((125.305 43.800, 125.310 43.805, 125.305 43.810, 125.300 43.805, 125.305 43.800))",
        [125.300, 43.800, 125.310, 43.810],
        [
            (1, 125.3045, 43.8045, 125.3055, 43.8055),  # center (inside)
            (2, 125.3005, 43.8005, 125.3015, 43.8015),  # SW bbox corner (outside diamond)
            (3, 125.3085, 43.8005, 125.3095, 43.8015),  # SE bbox corner (outside diamond)
            (4, 125.3085, 43.8085, 125.3095, 43.8095),  # NE bbox corner (outside diamond)
            (5, 125.3005, 43.8085, 125.3015, 43.8095),  # NW bbox corner (outside diamond)
        ],
        1,
        1,
        id="rotated-diamond",
    ),
    pytest.param(
        "concave_C",
        "POLYGON ((125.300 43.800, 125.310 43.800, 125.310 43.803, 125.303 43.803, 125.303 43.807, 125.310 43.807, 125.310 43.810, 125.300 43.810, 125.300 43.800))",
        [125.300, 43.800, 125.310, 43.810],
        [
            (1, 125.301, 43.804, 125.302, 43.806),      # spine (inside)
            (2, 125.305, 43.801, 125.307, 43.802),      # lower jaw (inside)
            (3, 125.305, 43.808, 125.307, 43.809),      # upper jaw (inside)
            (4, 125.3022, 43.8045, 125.3034, 43.8055),  # straddles inner spine, centroid inside (125.3028)
            (5, 125.306, 43.804, 125.309, 43.806),      # hollow mouth (inside bbox, outside polygon!)
        ],
        4,
        4,
        id="concave-C-straddle-centroid-in",
    ),
    pytest.param(
        "donut_with_hole",
        "POLYGON ((125.300 43.800, 125.310 43.800, 125.310 43.810, 125.300 43.810, 125.300 43.800), "
        "(125.303 43.803, 125.307 43.803, 125.307 43.807, 125.303 43.807, 125.303 43.803))",
        [125.300, 43.800, 125.310, 43.810],
        [
            (1, 125.301, 43.801, 125.302, 43.802),      # outer ring (inside)
            (2, 125.308, 43.808, 125.309, 43.809),      # outer ring (inside)
            (3, 125.304, 43.804, 125.306, 43.806),      # strictly inside the hole (outside polygon!)
            (4, 125.3025, 43.8045, 125.3045, 43.8055),  # straddles hole edge, centroid in hole (125.3035)
        ],
        3,
        2,
        id="polygon-with-hole",
    ),
]


@pytest.mark.parametrize(
    "name,wkt,pbox,bldgs,exp_intersecting,exp_centroid",
    IRREGULAR_POLYGONS,
)
def test_irregular_polygon_true_counts_eliminate_bbox_inflation(
    tmp_path, name, wkt, pbox, bldgs, exp_intersecting, exp_centroid
):
    eng, db = _make_engine_db(tmp_path)
    try:
        db.execute(
            "INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (125.295,43.795,125.315,43.815,ST_MakeEnvelope(125.295,43.795,125.315,43.815))"
        )
        db.execute(
            "INSERT INTO plots (plot_id,name,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (1,?,?,?,?,?,ST_GeomFromText(?))",
            [name, pbox[0], pbox[1], pbox[2], pbox[3], wkt],
        )
        for bid, x0, y0, x1, y1 in bldgs:
            db.execute(
                "INSERT INTO buildings (bldg_id,height_m,min_lon,min_lat,max_lon,max_lat,geom) "
                "VALUES (?,18,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
                [bid, x0, y0, x1, y1, x0, y0, x1, y1],
            )

        scene = eng.get_white_model_scene(project_id="test", scope="plot", plot_id="1", context_pad_ratio=0.4)
        plot = scene["plots"][0]
        assert plot["intersecting_count"] == exp_intersecting
        assert plot["centroid_inside_count"] == exp_centroid
        assert plot["bldg_count"] == exp_centroid
        assert plot["bldg_count"] < len(bldgs)  # bbox would have counted all len(bldgs)
        assert scene["scope_metrics"] == {
            "intersecting_count": exp_intersecting,
            "centroid_inside_count": exp_centroid,
        }

        # Render in both 2D and 3D: parcel counts stay exact, viewport visible count includes surrounding context
        meta_2d = render_scene_white_model(scene, tmp_path / f"{name}_2d.png", mode="plan_white", width=640, height=480)
        meta_3d = render_scene_white_model(scene, tmp_path / f"{name}_3d.png", mode="white_model", width=640, height=480)
        for meta in (meta_2d, meta_3d):
            assert meta["intersecting_count"] == exp_intersecting
            assert meta["centroid_inside_count"] == exp_centroid
            assert meta["focused_buildings_count"] == exp_centroid
            assert meta["visible_count"] == len(bldgs)  # surrounding context buildings intact (not clipped!)
            assert len(meta["selection_outline_norm"]) >= 1
            assert len(meta["selection_outline_norm"][0]) >= 4
    finally:
        db.close()


def test_camera_rotation_changes_visible_count_without_changing_parcel_counts(tmp_path):
    eng, db = _make_engine_db(tmp_path)
    try:
        db.execute(
            "INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (125.295,43.795,125.315,43.815,ST_MakeEnvelope(125.295,43.795,125.315,43.815))"
        )
        # Tall tower right in front of a short building at low pitch so occlusion changes visible_count
        l_wkt = "POLYGON ((125.300 43.800, 125.306 43.800, 125.306 43.803, 125.303 43.803, 125.303 43.806, 125.300 43.806, 125.300 43.800))"
        db.execute(
            "INSERT INTO plots (plot_id,name,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (1,'RotationParcel',125.300,43.800,125.306,43.806,ST_GeomFromText(?))",
            [l_wkt],
        )
        # 2 inside parcel (1 tall tower + 1 short building behind it), 1 straddling, 2 outside in context
        rows = [
            (1, 90.0, 125.301, 43.801, 125.3025, 43.802),   # tall tower south
            (2, 6.0, 125.3013, 43.8022, 125.3022, 43.8028), # short building right north of tower
            (3, 15.0, 125.3028, 43.804, 125.3040, 43.805),  # straddles edge (centroid outside)
            (4, 15.0, 125.3045, 43.8045, 125.3055, 43.8055),# notch context
            (5, 15.0, 125.308, 43.808, 125.309, 43.809),    # outer context
        ]
        for bid, hm, x0, y0, x1, y1 in rows:
            db.execute(
                "INSERT INTO buildings (bldg_id,height_m,min_lon,min_lat,max_lon,max_lat,geom) "
                "VALUES (?,?,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
                [bid, hm, x0, y0, x1, y1, x0, y0, x1, y1],
            )
        scene = eng.get_white_model_scene(project_id="test", scope="plot", plot_id="1", context_pad_ratio=0.5)
        presets = ["birdseye_sw", "birdseye_se", "birdseye_nw", "overview_south", "custom_az0_p15", "custom_az45_p75"]
        visible_counts = set()
        for preset in presets:
            meta = render_scene_white_model(scene, tmp_path / f"{preset}.png", mode="white_model", view_preset=preset, width=640, height=480)
            # Parcel metrics are strictly invariant across all camera angles!
            assert meta["intersecting_count"] == 3
            assert meta["centroid_inside_count"] == 2
            visible_counts.add(meta["visible_count"])
        assert len(visible_counts) >= 2  # low-pitch occlusion changes viewport visible_count
    finally:
        db.close()


@pytest.mark.parametrize("mode", ["plan_white", "white_model", "canny"])
def test_redline_outline_visible_in_2d_and_3d_without_clipping_context(tmp_path, mode):
    eng, db = _make_engine_db(tmp_path)
    try:
        db.execute(
            "INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (125.295,43.795,125.315,43.815,ST_MakeEnvelope(125.295,43.795,125.315,43.815))"
        )
        l_wkt = "POLYGON ((125.300 43.800, 125.308 43.800, 125.308 43.803, 125.303 43.803, 125.303 43.808, 125.300 43.808, 125.300 43.800))"
        db.execute(
            "INSERT INTO plots (plot_id,name,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (1,'RedlinePlot',125.300,43.800,125.308,43.808,ST_GeomFromText(?))",
            [l_wkt],
        )
        # 1 inside, 1 straddling redline, 1 outside context
        for bid, x0, y0, x1, y1 in [
            (1, 125.301, 43.801, 125.302, 43.802),
            (2, 125.3025, 43.805, 125.3045, 43.806),  # straddling!
            (3, 125.306, 43.806, 125.307, 43.807),    # context in notch
        ]:
            db.execute(
                "INSERT INTO buildings (bldg_id,height_m,min_lon,min_lat,max_lon,max_lat,geom) "
                "VALUES (?,14,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
                [bid, x0, y0, x1, y1, x0, y0, x1, y1],
            )
        scene = eng.get_white_model_scene(project_id="test", scope="plot", plot_id="1", context_pad_ratio=0.5)
        p_off = tmp_path / f"{mode}_off.png"
        p_on = tmp_path / f"{mode}_on.png"
        meta_off = render_scene_white_model(scene, p_off, mode=mode, width=640, height=480, draw_selection_outline=False)
        meta_on = render_scene_white_model(scene, p_on, mode=mode, width=640, height=480, draw_selection_outline=True)

        assert meta_off["visible_count"] == meta_on["visible_count"] == 3  # no clipping!
        assert meta_off["selection_outline_norm"] == meta_on["selection_outline_norm"]
        assert len(meta_on["selection_outline_norm"]) == 1

        img_off = np.asarray(Image.open(p_off), dtype=np.int16)
        img_on = np.asarray(Image.open(p_on), dtype=np.int16)
        diff = np.max(np.abs(img_on - img_off), axis=2)
        assert np.count_nonzero(diff > 30) > 200  # clearly distinguishable redline pixels in both 2D and 3D

        # Bounded context guard: excessive pad_ratio must be rejected (never infinite loading)
        with pytest.raises(ValueError):
            eng.get_white_model_scene(project_id="test", scope="plot", plot_id="1", context_pad_ratio=50.0)
    finally:
        db.close()


def test_stage15_api_exposes_true_polygon_counts_and_outline(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    session = token_hex(16)
    monkeypatch.setenv("UD_SESSION_TOKEN", session)
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    reg = engine._ensure_registry()
    (engine.projects_root / "p1").mkdir()
    reg["projects"]["p1"] = {"project_id": "p1"}
    reg["active_project_id"] = "p1"
    engine._write_registry(reg)
    db = duckdb.connect(":memory:", config={"autoinstall_known_extensions": "false"})
    db.execute("LOAD spatial")
    engine._ensure_empty_schema(db, tmp_path)
    l_wkt = "POLYGON ((125.300 43.800, 125.310 43.800, 125.310 43.804, 125.304 43.804, 125.304 43.810, 125.300 43.810, 125.300 43.800))"
    db.execute(
        "INSERT INTO boundary (min_lon,min_lat,max_lon,max_lat,geom) "
        "VALUES (125.295,43.795,125.315,43.815,ST_MakeEnvelope(125.295,43.795,125.315,43.815))"
    )
    db.execute(
        "INSERT INTO plots (plot_id,name,min_lon,min_lat,max_lon,max_lat,geom) "
        "VALUES (1,'不规则地块A',125.300,43.800,125.310,43.810,ST_GeomFromText(?))",
        [l_wkt],
    )
    for bid, x0, y0, x1, y1 in [
        (1, 125.301, 43.801, 125.302, 43.802),      # inside
        (2, 125.3038, 43.805, 125.3050, 43.806),    # straddles, centroid outside
        (3, 125.307, 43.807, 125.308, 43.808),      # notch context
    ]:
        db.execute(
            "INSERT INTO buildings (bldg_id,height_m,min_lon,min_lat,max_lon,max_lat,geom) "
            "VALUES (?,16,?,?,?,?,ST_MakeEnvelope(?,?,?,?))",
            [bid, x0, y0, x1, y1, x0, y0, x1, y1],
        )
    engine._connections["p1"] = db
    monkeypatch.setattr(engine, "_get_connection", lambda _: db)
    monkeypatch.setattr(engine, "ensure_project_initialized", lambda _: {"tables": {}})
    monkeypatch.setattr(api, "get_writable_output_dir", lambda: tmp_path / "output")
    monkeypatch.setattr(api, "_scan_aigc_gallery_and_basemaps", lambda: ([], []))
    monkeypatch.setattr(api, "_resolve_target_plot_and_candidates", lambda: ({"name": "不规则地块A"}, []))

    app = FastAPI()

    @app.middleware("http")
    async def bind_current(request, call_next):
        with bind_project("p1"):
            return await call_next(request)

    app.include_router(api.router, dependencies=[Depends(verify_session_token)])
    app.include_router(project_layers.router)
    try:
        with TestClient(app, headers={"X-UD-Token": session}) as client:
            ctx = client.get("/api/v1/aigc/stage15/plan-context?project_id=p1&include_osm_context=false").json()
            assert ctx["plots"][0]["intersecting_count"] == 2
            assert ctx["plots"][0]["centroid_inside_count"] == 1
            assert ctx["plots"][0]["bldg_count"] == 1

            prev = client.post(
                "/api/v1/aigc/stage15/depth-preview",
                json={
                    "project_id": "p1",
                    "control_mode": "white_model",
                    "view_preset": "birdseye_sw",
                    "width": 512,
                    "height": 384,
                    "scope": "plot",
                    "plot_id": "1",
                    "target_plot_name": "不规则地块A",
                    "scene": {
                        "revision": 0,
                        "include_osm_context": False,
                        "overrides": {"boundary": True, "buildings": True, "roads": True, "water": True},
                    },
                },
            ).json()
            assert prev["intersecting_count"] == 2
            assert prev["centroid_inside_count"] == 1
            assert prev["visible_count"] == 3
            assert len(prev["selection_outline_norm"]) == 1
    finally:
        db.close()
