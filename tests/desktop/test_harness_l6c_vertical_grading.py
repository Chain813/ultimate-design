"""TDD engineering tests for L6-C Task 1A: DEM Vertical Grading, Road Longitudinal Slope,
Cut-Fill Earthwork Balance & Read-Only TerrainGradingStore.

Covers:
  1. C3 missing-terrain honesty (`MISSING_DEM_OR_ELEVATION_SAMPLES` — never assumes flat z=0).
  2. Strict parameter validation (`bool`, `NaN`, `inf`, negative compaction/retaining wall,
     `analysis_crs="auto"` normalization, DEM path traversal & missing file guards).
  3. Horn 3x3 terrain slope & aspect (`compute_horn_slope_aspect`) including >25 deg steep area.
  4. Synthetic 12% hill slope via `elevation_points`, contour LineStrings, real GeoTIFF DEM
     (`src.engines.map_relief._read`, both EPSG:4326 and projected UTM), and `dem_grid`:
     - Exact bisection cut-fill equilibrium (`balance_imbalance_pct < 5%`);
     - Flood floor enforcement (`z_pad >= flood_level + freeboard`, plus caller violation);
     - Road longitudinal caps (arterial >5%, collector >6%, branch >8%, accessible >8.33%)
       and flat <0.3% non-blocking `DRAINAGE_SLOPE_TOO_FLAT` warning;
     - Retaining wall height >6.0 m blocked (`RETAINING_WALL_HEIGHT_EXCEEDED`);
     - Semantic `overlay_geojson` layers (`cut_zone`, `fill_zone`, `steep_road_violation`,
       `high_retaining_wall`) and `scene_ir_elevation_patch`.
  5. `TerrainGradingStore` persistence inside `harness-proposals.duckdb`, duplicate 409 guard
     (`DUPLICATE_GRADING_PLAN_ID`), and 0-byte SHA-256 read-only immutability.
"""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

import duckdb
import numpy as np
from PIL import Image, TiffImagePlugin
import pytest
from pyproj import Transformer
from shapely.geometry import Point, box

from desktop.backend.harness_engineering import (
    MIN_DRAINAGE_GRADE_PCT,
    ROAD_MAX_GRADE_CAPS_PCT,
    STEEP_SLOPE_DEG_THRESHOLD,
    VERTICAL_GRADING_REV,
    TerrainGradingStore,
    compute_horn_slope_aspect,
    solve_vertical_grading,
)
from desktop.backend.harness_engineering.vertical_grading import _validate_dem_path
from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG

PID = "l6c_grading_site"
CD_LON, CD_LAT = 104.082, 30.669


def _plane_origin(lon0: float = CD_LON, lat0: float = CD_LAT):
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    return plane, origin_m


def _rect_wgs84(x0: float, y0: float, x1: float, y1: float, lon0: float = CD_LON, lat0: float = CD_LAT) -> dict:
    """Build a WGS-84 Polygon from local metric offsets (meters) around (lon0, lat0)."""
    plane, origin_m = _plane_origin(lon0, lat0)
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


def _line_wgs84(pts_m: list[tuple[float, float]], lon0: float = CD_LON, lat0: float = CD_LAT) -> dict:
    """Build a WGS-84 LineString from local metric offsets (meters) around (lon0, lat0)."""
    plane, origin_m = _plane_origin(lon0, lat0)
    coords = []
    for x, y in pts_m:
        out = plane.output(Point(origin_m.x + x, origin_m.y + y))
        coords.append([float(out["coordinates"][0]), float(out["coordinates"][1])])
    return {"type": "LineString", "coordinates": coords}


def _pt_wgs84(x: float, y: float, lon0: float = CD_LON, lat0: float = CD_LAT) -> tuple[float, float]:
    plane, origin_m = _plane_origin(lon0, lat0)
    out = plane.output(Point(origin_m.x + x, origin_m.y + y))
    return float(out["coordinates"][0]), float(out["coordinates"][1])


def _write_geotiff(
    path: Path,
    values: np.ndarray,
    *,
    epsg: int,
    origin_x: float,
    origin_y: float,
    dx: float,
    dy: float,
    pixel_is_point: bool = False,
    nodata: float | None = None,
) -> Path:
    """Write a real single-band float32 north-up GeoTIFF readable by `src.engines.map_relief._read`."""
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags.tagtype.update({33550: 12, 33922: 12, 34735: 3, 42113: 2})
    tx, ty = origin_x, origin_y
    if pixel_is_point:
        tx += dx / 2.0
        ty -= dy / 2.0
    tags[33550] = (float(dx), float(dy), 0.0)
    tags[33922] = (0.0, 0.0, 0.0, float(tx), float(ty), 0.0)
    crs_key = 2048 if epsg == 4326 else 3072
    tags[34735] = (1, 1, 0, 2, 1025, 0, 1, int(pixel_is_point) + 1, crs_key, 0, 1, int(epsg))
    if nodata is not None:
        tags[42113] = str(nodata)
    Image.fromarray(values.astype(np.float32)).save(path, format="TIFF", tiffinfo=tags)
    return path


def _slope_points(
    *,
    slope_x: float = 0.12,
    slope_y: float = 0.0,
    z0: float = 100.0,
    xs: list[float] | None = None,
    ys: list[float] | None = None,
) -> list[dict]:
    """Generate elevation samples mixing GeoJSON Point Features and {lon, lat, z_m} dicts."""
    xs = xs if xs is not None else [-20.0, 20.0, 60.0, 100.0, 140.0, 180.0]
    ys = ys if ys is not None else [-20.0, 20.0, 60.0, 100.0, 140.0]
    samples: list[dict] = []
    idx = 0
    for y in ys:
        for x in xs:
            lon, lat = _pt_wgs84(x, y)
            z = z0 + slope_x * x + slope_y * y
            if idx % 3 == 0:
                samples.append({"lon": lon, "lat": lat, "z_m": z})
            elif idx % 3 == 1:
                samples.append({
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {"elevation_m": z},
                })
            else:
                samples.append({
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "z_m": z,
                })
            idx += 1
    return samples


# ── 1. C3 Honesty: Missing Terrain Never Defaults to Flat z=0 ──


def test_vertical_grading_missing_dem_returns_insufficient_data():
    parcel = _rect_wgs84(0, 0, 120, 100)
    pads = [{"id": "b1", "geometry": _rect_wgs84(20, 20, 60, 50)}]
    roads = [{"id": "r1", "geometry": _line_wgs84([(0, 10), (120, 10)]), "road_class": "arterial"}]

    res = solve_vertical_grading(parcel_boundary=parcel, pads=pads, roads=roads)

    assert res["operator_rev"] == VERTICAL_GRADING_REV
    assert res["status"] == "insufficient_data"
    assert res["reason_code"] == "MISSING_DEM_OR_ELEVATION_SAMPLES"
    assert "dem_or_elevation_samples" in res["missing_inputs"]
    assert res["terrain_summary"] is None
    assert res["earthwork_summary"] is None
    assert res["scene_ir_elevation_patch"] == {}
    assert res["overlay_geojson"]["features"] == []


def test_vertical_grading_empty_or_too_few_elevation_points_returns_insufficient_data():
    parcel = _rect_wgs84(0, 0, 100, 100)
    lon, lat = _pt_wgs84(50, 50)

    res_empty = solve_vertical_grading(parcel_boundary=parcel, elevation_points=[])
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "MISSING_DEM_OR_ELEVATION_SAMPLES"

    res_single = solve_vertical_grading(
        parcel_boundary=parcel,
        elevation_points=[{"lon": lon, "lat": lat, "z_m": 100.0}],
    )
    assert res_single["status"] == "insufficient_data"
    assert res_single["reason_code"] == "MISSING_DEM_OR_ELEVATION_SAMPLES"


def test_vertical_grading_missing_parcel_returns_insufficient_data():
    res = solve_vertical_grading(parcel_boundary=None, elevation_points=_slope_points())
    assert res["status"] == "insufficient_data"
    assert res["reason_code"] == "MISSING_PARCEL_BOUNDARY"
    assert "parcel_boundary" in res["missing_inputs"]


# ── 2. Strict Parameter Validation & Security Guards ──


@pytest.mark.parametrize(
    "kwargs",
    [
        {"compaction_factor": True},
        {"compaction_factor": float("nan")},
        {"compaction_factor": float("inf")},
        {"compaction_factor": -1.05},
        {"compaction_factor": 0.0},
        {"max_retaining_wall_m": False},
        {"max_retaining_wall_m": float("nan")},
        {"max_retaining_wall_m": -0.5},
        {"flood_freeboard_m": -0.1},
        {"flood_freeboard_m": True},
        {"design_flood_level_m": True},
        {"design_flood_level_m": float("inf")},
        {"road_sample_step_m": 0.0},
        {"road_sample_step_m": -5.0},
        {"analysis_crs": 4326},
    ],
)
def test_vertical_grading_rejects_invalid_numeric_or_bool_params(kwargs):
    parcel = _rect_wgs84(0, 0, 100, 100)
    with pytest.raises(ValueError):
        solve_vertical_grading(parcel_boundary=parcel, elevation_points=_slope_points(), **kwargs)


def test_vertical_grading_dem_path_traversal_and_missing_file_guarded(tmp_path):
    parcel = _rect_wgs84(0, 0, 100, 100)

    with pytest.raises(ValueError, match="TRAVERSAL|INVALID_DEM_PATH"):
        solve_vertical_grading(parcel_boundary=parcel, dem_path="../escape_secret.tif")

    with pytest.raises(ValueError, match="NOT_FOUND|MISSING"):
        solve_vertical_grading(parcel_boundary=parcel, dem_path=tmp_path / "does_not_exist.tif")


# ── 3. Horn 3x3 Terrain Slope & Aspect ──


def test_compute_horn_slope_aspect_exact_ramps_and_steep_area():
    # Cartesian (y increases with row): 20x20 grid, 5m cell
    cell = 5.0
    rows, cols = 20, 20
    yy, xx = np.indices((rows, cols), dtype=np.float64)
    x_m = xx * cell
    y_m = yy * cell

    # 12% east-rising plane -> downhill faces West (270 deg), steep_area_gt25_pct == 0%
    z_12 = 100.0 + 0.12 * x_m
    res_12 = compute_horn_slope_aspect(z_12, cell_size_m=cell)
    assert res_12["mean_slope_pct"] == pytest.approx(12.0, abs=0.05)
    assert res_12["max_slope_pct"] == pytest.approx(12.0, abs=0.05)
    assert res_12["steep_area_gt25_pct"] == pytest.approx(0.0, abs=1e-6)
    assert res_12["min_elevation_m"] == pytest.approx(100.0, abs=1e-3)
    assert res_12["max_elevation_m"] == pytest.approx(100.0 + 0.12 * 19 * cell, abs=1e-3)
    # Interior aspect faces West (270 deg)
    assert float(np.nanmean(res_12["aspect_deg_grid"][2:-2, 2:-2])) == pytest.approx(270.0, abs=0.5)

    # 60% north-rising plane -> atan(0.60) = 30.96 deg > 25 deg -> steep_area_gt25_pct == 100%, faces South (180 deg)
    z_60 = 50.0 + 0.60 * y_m
    res_60 = compute_horn_slope_aspect(z_60, cell_size_m=cell)
    assert res_60["mean_slope_pct"] == pytest.approx(60.0, abs=0.05)
    assert res_60["steep_area_gt25_pct"] == pytest.approx(100.0, abs=1e-6)
    assert float(np.nanmean(res_60["aspect_deg_grid"][2:-2, 2:-2])) == pytest.approx(180.0, abs=0.5)

    # Masked half-flat / half-steep check
    z_mix = np.where(yy >= 10, 50.0 + 0.60 * (y_m - 10 * cell), 50.0)
    mask = np.zeros((rows, cols), dtype=bool)
    mask[2:8, 2:18] = True   # 6 rows flat (0%)
    mask[12:18, 2:18] = True  # 6 rows steep (60% > 46.63%)
    res_mix = compute_horn_slope_aspect(z_mix, cell_size_m=cell, mask=mask)
    assert res_mix["steep_area_gt25_pct"] == pytest.approx(50.0, abs=0.5)
    assert STEEP_SLOPE_DEG_THRESHOLD == pytest.approx(25.0)


# ── 4. Synthetic 12% Hill Slope via elevation_points: Cut-Fill, Flood Floor, Roads, Overlays ──


def test_sloped_hill_balanced_cut_fill_flood_floor_and_road_caps():
    parcel = _rect_wgs84(0, 0, 160, 120)
    pts = _slope_points(slope_x=0.12, slope_y=0.0, z0=100.0)

    # Pad 1: 40m x 30m at x=[20, 60] (natural z 102.4..107.2, max edge step ~2.4m <= 6.0m)
    pad_a = {"id": "bldg_A", "name": "1号教学楼台地", "geometry": _rect_wgs84(20, 20, 60, 50)}

    # Roads:
    # 1) Compliant collector running diagonally (~4.0% grade <= 6.0% cap)
    #    dx=30, dy=84.85 -> L=90, dz=3.6 -> grade=4.0%
    road_ok = {
        "id": "rd_collector_ok",
        "name": "次干路",
        "geometry": _line_wgs84([(10, 10), (40, 94.85)]),
        "road_class": "collector",
    }
    # 2) Flat N-S road along contour (~0.0% grade < 0.3% drainage threshold -> non-blocking warning)
    road_flat = {
        "id": "rd_branch_flat",
        "name": "沿等高线支路",
        "geometry": _line_wgs84([(80, 10), (80, 110)]),
        "road_class": "branch",
    }

    res_ok = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_a],
        roads=[road_ok, road_flat],
        elevation_points=pts,
        compaction_factor=1.05,
        max_retaining_wall_m=6.0,
        analysis_crs="auto",
    )

    assert res_ok["status"] == "ok"
    assert res_ok["reason_code"] == "OK"
    assert res_ok["terrain_source"] == "elevation_points"
    assert res_ok["analysis_crs"] and res_ok["analysis_crs"].startswith("EPSG:")

    ts = res_ok["terrain_summary"]
    assert ts["mean_slope_pct"] == pytest.approx(12.0, abs=0.5)
    assert ts["max_slope_pct"] == pytest.approx(12.0, abs=0.8)
    assert ts["min_elevation_m"] == pytest.approx(100.0, abs=0.5)
    assert ts["max_elevation_m"] == pytest.approx(119.2, abs=0.5)
    assert ts["steep_area_gt25_pct"] == pytest.approx(0.0, abs=0.1)

    ew = res_ok["earthwork_summary"]
    assert ew["balance_imbalance_pct"] < 5.0
    assert ew["total_cut_volume_m3"] > 100.0
    assert ew["total_fill_volume_m3"] > 100.0
    assert abs(ew["net_earthwork_m3"]) < 10.0

    pad_res = res_ok["pads"][0]
    assert pad_res["pad_id"] == "bldg_A"
    assert pad_res["balance_imbalance_pct"] < 1.0
    assert pad_res["cut_volume_m3"] == pytest.approx(1.05 * pad_res["fill_volume_m3"], rel=0.01)
    assert pad_res["balanced_z_m"] < pad_res["natural_z_mean_m"]
    assert pad_res["max_retaining_wall_m_actual"] < 3.0
    assert pad_res["retaining_wall_exceeded"] is False
    assert res_ok["scene_ir_elevation_patch"]["bldg_A"] == pytest.approx(pad_res["design_z_m"], abs=1e-3)

    # Check non-blocking flat drainage warning
    assert any(
        w["code"] == "DRAINAGE_SLOPE_TOO_FLAT" and w["road_id"] == "rd_branch_flat"
        for w in res_ok["warnings"]
    )
    assert MIN_DRAINAGE_GRADE_PCT == pytest.approx(0.3)

    # Check cut_zone and fill_zone overlays emitted
    layers = {f["properties"]["layer"] for f in res_ok["overlay_geojson"]["features"]}
    assert "cut_zone" in layers
    assert "fill_zone" in layers

    # Flood floor enforcement: balanced z ~104.77m -> flood 106.0 + 0.5 = 106.5m clamps z_pad >= 106.5m
    res_flood = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_a],
        roads=[road_ok],
        elevation_points=pts,
        design_flood_level_m=106.0,
        flood_freeboard_m=0.5,
    )
    assert res_flood["status"] == "ok"
    assert res_flood["pads"][0]["design_z_m"] >= 106.5 - 1e-6
    assert res_flood["pads"][0]["flood_clamped"] is True
    assert res_flood["scene_ir_elevation_patch"]["bldg_A"] >= 106.5 - 1e-3

    # Explicit caller design_z_m below flood floor -> blocked
    pad_low = {"id": "bldg_low", "geometry": _rect_wgs84(20, 20, 60, 50), "design_z_m": 105.0}
    res_low = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_low],
        elevation_points=pts,
        design_flood_level_m=106.0,
        flood_freeboard_m=0.5,
    )
    assert res_low["status"] == "blocked"
    assert any(v["code"] == "PAD_BELOW_FLOOD_SAFETY_FLOOR" for v in res_low["violations"])

    # Road longitudinal grade violations: arterial (>5%) and branch (>8%) on 12% slope
    steep_arterial = {
        "id": "rd_art_steep",
        "geometry": _line_wgs84([(10, 30), (130, 30)]),
        "road_class": "arterial",
    }
    steep_branch = {
        "id": "rd_br_steep",
        "geometry": _line_wgs84([(10, 80), (130, 80)]),
        "level": "level 3",
    }
    res_roads = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_a],
        roads=[steep_arterial, steep_branch],
        elevation_points=pts,
    )
    assert res_roads["status"] == "blocked"
    assert res_roads["reason_code"] == "ROAD_LONGITUDINAL_SLOPE_EXCEEDED"
    road_map = {r["road_id"]: r for r in res_roads["road_slopes"]}
    assert road_map["rd_art_steep"]["status"] == "blocked"
    assert road_map["rd_art_steep"]["max_allowed_grade_pct"] == pytest.approx(5.0)
    assert road_map["rd_art_steep"]["max_grade_pct"] == pytest.approx(12.0, abs=0.4)
    assert road_map["rd_br_steep"]["status"] == "blocked"
    assert road_map["rd_br_steep"]["max_allowed_grade_pct"] == pytest.approx(8.0)
    assert road_map["rd_br_steep"]["max_grade_pct"] == pytest.approx(12.0, abs=0.4)
    assert ROAD_MAX_GRADE_CAPS_PCT["accessible"] == pytest.approx(8.33)
    steep_layers = [
        f for f in res_roads["overlay_geojson"]["features"]
        if f["properties"]["layer"] == "steep_road_violation"
    ]
    assert len(steep_layers) >= 2


def test_contour_linestrings_and_retaining_wall_exceeded():
    parcel = _rect_wgs84(0, 0, 120, 100)
    # 25% steep east-rising slope via contour LineStrings every 20m (+5m per 20m)
    contours = []
    for x in (-20, 0, 20, 40, 60, 80, 100, 120, 140):
        contours.append({
            "type": "Feature",
            "geometry": _line_wgs84([(x, -20), (x, 120)]),
            "properties": {"z_m": 100.0 + 0.25 * x},
        })
    # Wide 80m pad across 25% slope -> 20m drop -> balanced edge wall ~10m > 6.0m limit
    big_pad = {"building_id": "terrace_1", "geometry": _rect_wgs84(20, 20, 100, 80)}

    res = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[big_pad],
        elevation_points=contours,
        max_retaining_wall_m=6.0,
    )
    assert res["status"] == "blocked"
    assert res["reason_code"] == "RETAINING_WALL_HEIGHT_EXCEEDED"
    assert res["terrain_summary"]["mean_slope_pct"] == pytest.approx(25.0, abs=0.8)
    pad_res = res["pads"][0]
    assert pad_res["pad_id"] == "terrace_1"
    assert pad_res["max_retaining_wall_m_actual"] > 9.0
    assert pad_res["retaining_wall_exceeded"] is True
    assert "terrace_1" in res["scene_ir_elevation_patch"]
    wall_feats = [
        f for f in res["overlay_geojson"]["features"]
        if f["properties"]["layer"] == "high_retaining_wall"
    ]
    assert len(wall_feats) >= 1


# ── 5. Real GeoTIFF DEM Ingestion via `src.engines.map_relief._read` ──


def test_real_geotiff_dem_ingestion_epsg4326_and_projected_utm(tmp_path):
    parcel = _rect_wgs84(0, 0, 120, 100)
    pad = {"id": "pad_tif", "geometry": _rect_wgs84(20, 20, 60, 60)}
    road_steep = {
        "id": "rd_tif_steep",
        "geometry": _line_wgs84([(10, 50), (110, 50)]),
        "road_class": "arterial",
    }

    # Build a real projected UTM GeoTIFF with exact 12% eastward slope
    plane, origin_m = _plane_origin()
    epsg = plane.dst.to_epsg()
    assert epsg is not None
    cell = 2.0
    nrows, ncols = 90, 100
    west_x = origin_m.x - 30.0
    north_y = origin_m.y + 140.0
    cols_idx = np.arange(ncols, dtype=np.float32)
    # Cell center X = west_x + (col + 0.5) * cell; z = 200 + 0.12 * (x - origin_m.x)
    x_centers = west_x + (cols_idx + 0.5) * cell
    z_row = (200.0 + 0.12 * (x_centers - origin_m.x)).astype(np.float32)
    z_utm = np.tile(z_row[None, :], (nrows, 1))
    # Inject a far-corner nodata pixel to verify nodata handling
    z_utm[0, 0] = -9999.0

    utm_tif = _write_geotiff(
        tmp_path / "hill_12pct_utm.tif",
        z_utm,
        epsg=epsg,
        origin_x=west_x,
        origin_y=north_y,
        dx=cell,
        dy=cell,
        nodata=-9999.0,
    )

    res_utm = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad],
        roads=[road_steep],
        dem_path=utm_tif,
    )
    assert res_utm["terrain_source"] == "geotiff_dem"
    assert res_utm["status"] == "blocked"
    assert res_utm["reason_code"] == "ROAD_LONGITUDINAL_SLOPE_EXCEEDED"
    assert res_utm["terrain_summary"]["mean_slope_pct"] == pytest.approx(12.0, abs=0.4)
    assert res_utm["pads"][0]["balance_imbalance_pct"] < 1.0
    assert res_utm["pads"][0]["design_z_m"] == pytest.approx(204.8, abs=0.4)
    assert res_utm["road_slopes"][0]["max_grade_pct"] == pytest.approx(12.0, abs=0.5)
    assert res_utm["scene_ir_elevation_patch"]["pad_tif"] == pytest.approx(res_utm["pads"][0]["design_z_m"], abs=1e-3)

    # Also verify geographic EPSG:4326 GeoTIFF via map_relief._read
    to_wgs = Transformer.from_crs(plane.dst, 4326, always_xy=True)
    lon_w, lat_s = to_wgs.transform(origin_m.x - 40.0, origin_m.y - 40.0)
    lon_e, lat_n = to_wgs.transform(origin_m.x + 180.0, origin_m.y + 160.0)
    g_rows, g_cols = 80, 90
    dlon = (lon_e - lon_w) / g_cols
    dlat = (lat_n - lat_s) / g_rows
    lons = lon_w + (np.arange(g_cols) + 0.5) * dlon
    lats = lat_n - (np.arange(g_rows) + 0.5) * dlat
    ll_lon, ll_lat = np.meshgrid(lons, lats)
    to_utm = Transformer.from_crs(4326, plane.dst, always_xy=True)
    mx, _ = to_utm.transform(ll_lon, ll_lat)
    z_4326 = (200.0 + 0.12 * (mx - origin_m.x)).astype(np.float32)

    wgs_tif = _write_geotiff(
        tmp_path / "hill_12pct_4326.tif",
        z_4326,
        epsg=4326,
        origin_x=lon_w,
        origin_y=lat_n,
        dx=dlon,
        dy=dlat,
        pixel_is_point=True,
    )
    res_4326 = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad],
        dem_path=wgs_tif,
    )
    assert res_4326["status"] == "ok"
    assert res_4326["terrain_source"] == "geotiff_dem"
    assert res_4326["terrain_summary"]["mean_slope_pct"] == pytest.approx(12.0, abs=0.5)
    assert res_4326["pads"][0]["balance_imbalance_pct"] < 1.0


# ── 6. Programmatic `dem_grid` Input ──


def test_dem_grid_programmatic_input():
    parcel = _rect_wgs84(0, 0, 100, 100)
    pad = {"id": "pad_grid", "geometry": _rect_wgs84(20, 20, 60, 60)}
    plane, origin_m = _plane_origin()

    cell = 5.0
    nrows, ncols = 30, 30
    ox = origin_m.x - 20.0
    oy = origin_m.y - 20.0
    _, cc = np.indices((nrows, ncols), dtype=np.float64)
    x_centers = ox + (cc + 0.5) * cell
    elev = 50.0 + 0.10 * (x_centers - origin_m.x)

    res = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad],
        dem_grid={
            "elevations_m": elev,
            "cell_size_m": cell,
            "origin_x_m": ox,
            "origin_y_m": oy,
        },
    )
    assert res["status"] == "ok"
    assert res["terrain_source"] == "dem_grid"
    assert res["terrain_summary"]["mean_slope_pct"] == pytest.approx(10.0, abs=0.3)
    assert res["pads"][0]["balance_imbalance_pct"] < 1.0
    assert res["scene_ir_elevation_patch"]["pad_grid"] == pytest.approx(54.0, abs=0.4)


def test_accessible_walkway_cap_oversized_grid_clamping_and_disjoint_geotiff(tmp_path):
    parcel = _rect_wgs84(0, 0, 120, 100)
    # 9% eastward slope: accessible walk running straight E-W (9% > 8.33%) blocked,
    # while angled walk (~7.5% <= 8.33%) passes.
    pts = _slope_points(slope_x=0.09, slope_y=0.0, z0=50.0)
    walk_steep = {
        "id": "walk_steep",
        "geometry": _line_wgs84([(10, 20), (110, 20)]),
        "road_class": "accessible",
    }
    # dx=50, dy=33.17 -> L=60, dz=4.5 -> grade=7.5% <= 8.33%
    walk_ok = {
        "id": "walk_ok",
        "geometry": _line_wgs84([(10, 40), (60, 73.17)]),
        "road_class": "walk",
    }
    res_walk = solve_vertical_grading(
        parcel_boundary=parcel,
        roads=[walk_steep, walk_ok],
        elevation_points=pts,
    )
    assert res_walk["status"] == "blocked"
    rmap = {r["road_id"]: r for r in res_walk["road_slopes"]}
    assert rmap["walk_steep"]["status"] == "blocked"
    assert rmap["walk_steep"]["max_allowed_grade_pct"] == pytest.approx(8.33)
    assert rmap["walk_ok"]["status"] == "ok"
    assert rmap["walk_ok"]["max_allowed_grade_pct"] == pytest.approx(8.33)

    # Oversized 160x160 dem_grid gets bounded cleanly to <= 128x128
    plane, origin_m = _plane_origin()
    big_elev = np.full((160, 160), 88.0, dtype=np.float64)
    res_big = solve_vertical_grading(
        parcel_boundary=parcel,
        dem_grid={
            "elevations_m": big_elev,
            "cell_size_m": 1.0,
            "origin_x_m": origin_m.x - 10.0,
            "origin_y_m": origin_m.y - 10.0,
        },
    )
    assert res_big["status"] == "ok"
    assert res_big["terrain_summary"]["grid_shape"][0] <= 128
    assert res_big["terrain_summary"]["grid_shape"][1] <= 128

    # Disjoint GeoTIFF (far away in another province) -> honest insufficient_data
    far_tif = _write_geotiff(
        tmp_path / "far_away.tif",
        np.full((20, 20), 100.0, dtype=np.float32),
        epsg=4326,
        origin_x=116.3,
        origin_y=39.95,
        dx=0.001,
        dy=0.001,
    )
    res_far = solve_vertical_grading(parcel_boundary=parcel, dem_path=far_tif)
    assert res_far["status"] == "insufficient_data"
    assert res_far["reason_code"] == "MISSING_DEM_OR_ELEVATION_SAMPLES"

    # allowed_dem_root rejects GeoTIFF outside root
    other_dir = tmp_path / "allowed_only"
    other_dir.mkdir()
    with pytest.raises(ValueError, match="TRAVERSAL"):
        solve_vertical_grading(
            parcel_boundary=parcel,
            dem_path=far_tif,
            allowed_dem_root=other_dir,
        )


# ── 7. TerrainGradingStore: Persistence, Duplicate 409 & 0-Byte Read-Only Immutability ──


def test_terrain_grading_store_roundtrip_duplicate_409_and_readonly_immutability(tmp_path):
    project_dir = tmp_path / PID
    project_dir.mkdir(parents=True, exist_ok=True)

    # Simulate pre-existing read-only workspace.duckdb
    ws_path = project_dir / "workspace.duckdb"
    ws_path.write_bytes(b"readonly-workspace-sentinel-bytes")
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()

    store = TerrainGradingStore(project_dir, PID)
    db_file = project_dir / "harness-proposals.duckdb"

    # 1) Non-existent DB: reads return empty/None without creating DB file
    assert store.list_plans() == []
    assert store.get_plan("tgp_missing") is None
    assert not db_file.exists()

    # 2) Existing DB WITHOUT terrain_grading_plans table: read_only=True + _table_exists_ro keeps 0-byte SHA-256
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        db.execute("CREATE TABLE dummy_other (id INTEGER)")
    sha_pre_read = sha256(db_file.read_bytes()).hexdigest()

    assert store.list_plans() == []
    assert store.get_plan("tgp_missing") is None
    assert sha256(db_file.read_bytes()).hexdigest() == sha_pre_read

    # 3) Save real vertical grading plan and verify roundtrip
    parcel = _rect_wgs84(0, 0, 120, 100)
    pad = {"id": "b1", "geometry": _rect_wgs84(20, 20, 60, 50)}
    result = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad],
        elevation_points=_slope_points(slope_x=0.12),
    )
    saved = store.save_plan(
        request_payload={"parcel_boundary": parcel, "pads": [pad]},
        result=result,
        plan_id="tgp_hill_001",
        title="坡地竖向平衡方案",
        boundary_revision="rev_1",
        project_version=3,
        note="L6-C Task 1A unit test",
    )
    assert saved["plan_id"] == "tgp_hill_001"
    assert saved["status"] == "ok"
    assert "b1" in saved["scene_ir_elevation_patch"]

    # 4) Duplicate plan_id raises StoreError(409, DUPLICATE_GRADING_PLAN_ID)
    with pytest.raises(StoreError) as exc_info:
        store.save_plan(
            request_payload={"parcel_boundary": parcel},
            result=result,
            plan_id="tgp_hill_001",
        )
    assert exc_info.value.code == "DUPLICATE_GRADING_PLAN_ID"
    assert exc_info.value.status_code == 409

    # 5) 0-byte SHA-256 immutability on subsequent reads
    sha_after_save = sha256(db_file.read_bytes()).hexdigest()
    listed = store.list_plans()
    assert len(listed) == 1
    assert listed[0]["plan_id"] == "tgp_hill_001"
    assert listed[0]["scene_ir_elevation_patch"] == result["scene_ir_elevation_patch"]

    fetched = store.get_plan("tgp_hill_001")
    assert fetched is not None
    assert fetched["result_digest"] == saved["result_digest"]
    assert fetched["result"]["earthwork_summary"] == result["earthwork_summary"]
    assert sha256(db_file.read_bytes()).hexdigest() == sha_after_save

    # 6) workspace.duckdb untouched
    assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before


# ── 8. Review-Fix Regression Tests (Issues #1–#6 + Additional Edge Cases) ──


def _poly_wgs84(ring_m: list[tuple[float, float]], lon0: float = CD_LON, lat0: float = CD_LAT) -> dict:
    """Build a WGS-84 Polygon from a closed ring of local metric offsets (meters)."""
    plane, origin_m = _plane_origin(lon0, lat0)
    coords = []
    for x, y in ring_m:
        out = plane.output(Point(origin_m.x + x, origin_m.y + y))
        coords.append([float(out["coordinates"][0]), float(out["coordinates"][1])])
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    return {"type": "Polygon", "coordinates": [coords]}


def test_vertical_grading_rejects_symlink_or_junction_ancestor_dir(tmp_path):
    """Issue #1: Symlink or NTFS junction ancestor directory MUST be rejected."""
    target_dir = tmp_path / "real_dem_target"
    nested_dir = target_dir / "nested"
    nested_dir.mkdir(parents=True)

    plane, origin_m = _plane_origin()
    epsg = plane.dst.to_epsg()
    assert epsg is not None
    z_flat = np.full((10, 10), 100.0, dtype=np.float32)
    _write_geotiff(
        target_dir / "dem.tif",
        z_flat,
        epsg=epsg,
        origin_x=origin_m.x - 10.0,
        origin_y=origin_m.y + 110.0,
        dx=12.0,
        dy=12.0,
    )
    _write_geotiff(
        nested_dir / "deep.tif",
        z_flat,
        epsg=epsg,
        origin_x=origin_m.x - 10.0,
        origin_y=origin_m.y + 110.0,
        dx=12.0,
        dy=12.0,
    )

    junc_dir = tmp_path / "junc_dir"
    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junc_dir), str(target_dir)],
            check=True,
            capture_output=True,
        )
        assert junc_dir.is_junction()
    else:
        os.symlink(target_dir, junc_dir, target_is_directory=True)
        assert junc_dir.is_symlink()

    parcel = _rect_wgs84(0, 0, 100, 100)
    try:
        with pytest.raises(ValueError, match="DEM_PATH_SYMLINK_FORBIDDEN"):
            _validate_dem_path(junc_dir / "dem.tif")
        with pytest.raises(ValueError, match="DEM_PATH_SYMLINK_FORBIDDEN"):
            _validate_dem_path(junc_dir / "nested" / "deep.tif")
        with pytest.raises(ValueError, match="DEM_PATH_SYMLINK_FORBIDDEN"):
            solve_vertical_grading(
                parcel_boundary=parcel,
                dem_path=junc_dir / "dem.tif",
                allowed_dem_root=tmp_path,
            )
    finally:
        if junc_dir.exists() or junc_dir.is_symlink():
            if sys.platform == "win32":
                os.rmdir(junc_dir)
            else:
                junc_dir.unlink()


def test_partial_dem_nodata_pad_no_area_extrapolation_and_honest_status(tmp_path):
    """Issue #2 (Pad): Half-nodata pad MUST NOT extrapolate earthwork to 100% area or return ok."""
    parcel = _rect_wgs84(0, 0, 120, 100)
    pad_box = _rect_wgs84(20, 20, 60, 60)  # 40m x 40m = 1600 m2
    plane, origin_m = _plane_origin()
    epsg = plane.dst.to_epsg()
    assert epsg is not None

    cell = 2.0
    nrows, ncols = 80, 90
    west_x = origin_m.x - 20.0
    north_y = origin_m.y + 130.0
    x_centers = west_x + (np.arange(ncols, dtype=np.float32) + 0.5) * cell
    # Flat 100m terrain so explicit design_z_m=102.0 has exact 2.0m fill depth:
    # full pad fill = 1600 * 2.0 = 3200 m3; half-covered pad MUST be ~1600 m3 (NEVER 3200 m3!)
    z_full = np.full((nrows, ncols), 100.0, dtype=np.float32)
    z_half = z_full.copy()
    # Mark east half of pad (x >= origin_m.x + 40.0) as -9999 nodata
    z_half[:, x_centers >= (origin_m.x + 40.0)] = -9999.0

    tif_full = _write_geotiff(
        tmp_path / "flat_full.tif",
        z_full,
        epsg=epsg,
        origin_x=west_x,
        origin_y=north_y,
        dx=cell,
        dy=cell,
        nodata=-9999.0,
    )
    tif_half = _write_geotiff(
        tmp_path / "flat_half_nodata.tif",
        z_half,
        epsg=epsg,
        origin_x=west_x,
        origin_y=north_y,
        dx=cell,
        dy=cell,
        nodata=-9999.0,
    )

    pad_caller = {"id": "p_half", "geometry": pad_box, "design_z_m": 102.0}
    res_full = solve_vertical_grading(parcel_boundary=parcel, pads=[pad_caller], dem_path=tif_full)
    res_half = solve_vertical_grading(parcel_boundary=parcel, pads=[pad_caller], dem_path=tif_half)

    assert res_full["status"] == "ok"
    assert res_full["pads"][0]["fill_volume_m3"] == pytest.approx(3200.0, rel=0.05)

    assert res_half["status"] == "insufficient_data"
    assert res_half["missing_inputs"]  # NEVER empty on insufficient_data
    assert "dem_coverage" in res_half["missing_inputs"]
    pad_half = res_half["pads"][0]
    assert pad_half["status"] == "insufficient_data"
    assert pad_half["reason_code"] == "PARTIAL_DEM_NODATA"
    assert pad_half["partial_dem_coverage"] is True
    assert 40.0 <= pad_half["dem_coverage_pct"] <= 60.0
    assert pad_half["covered_area_m2"] == pytest.approx(800.0, rel=0.15)
    # Must NOT extrapolate to 3200 m3!
    assert pad_half["fill_volume_m3"] == pytest.approx(1600.0, rel=0.15)
    assert pad_half["fill_volume_m3"] < 0.7 * res_full["pads"][0]["fill_volume_m3"]

    # Hard violation on covered portion (caller design_z_m=102.0 < flood_floor 105.5) keeps status="blocked"
    # while still exposing partial_dem_coverage=True and dem_coverage_pct!
    res_half_flood = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_caller],
        dem_path=tif_half,
        design_flood_level_m=105.0,
        flood_freeboard_m=0.5,
    )
    assert res_half_flood["status"] == "blocked"
    assert res_half_flood["reason_code"] == "PAD_BELOW_FLOOD_SAFETY_FLOOR"
    pad_hf = res_half_flood["pads"][0]
    assert pad_hf["status"] == "blocked"
    assert pad_hf["partial_dem_coverage"] is True
    assert 40.0 <= pad_hf["dem_coverage_pct"] <= 60.0


def test_partial_dem_nodata_road_honest_status_and_violation_priority():
    """Issue #2 (Road): Road partially crossing NaN nodata MUST NOT return ok; hard grade violation stays blocked."""
    parcel = _rect_wgs84(0, 0, 120, 100)
    plane, origin_m = _plane_origin()
    cell = 2.0
    nrows, ncols = 70, 80
    ox = origin_m.x - 10.0
    oy = origin_m.y - 10.0
    _, cc = np.indices((nrows, ncols), dtype=np.float64)
    x_centers = ox + (cc + 0.5) * cell

    # 1) Compliant 3% slope on west half, NaN nodata on east half (x > origin_m.x + 60)
    elev_ok = 100.0 + 0.03 * (x_centers - origin_m.x)
    elev_ok[x_centers > (origin_m.x + 60.0)] = np.nan

    road = {
        "id": "rd_partial",
        "geometry": _line_wgs84([(10, 50), (110, 50)]),
        "road_class": "arterial",
    }
    res_partial = solve_vertical_grading(
        parcel_boundary=parcel,
        roads=[road],
        dem_grid={"elevations_m": elev_ok, "cell_size_m": cell, "origin_x_m": ox, "origin_y_m": oy},
    )
    assert res_partial["status"] == "insufficient_data"
    assert res_partial["missing_inputs"]
    assert "dem_coverage" in res_partial["missing_inputs"]
    r_sum = res_partial["road_slopes"][0]
    assert r_sum["status"] == "insufficient_data"
    assert r_sum["reason_code"] == "PARTIAL_DEM_NODATA"
    assert r_sum["skipped_nan_segments"] > 0
    assert r_sum["partial_dem_coverage"] is True
    assert 30.0 <= r_sum["dem_coverage_pct"] <= 70.0

    # 2) Steep 10% slope (> 5% arterial cap) on west half, NaN on east half -> keeps blocked + partial flag
    elev_steep = 100.0 + 0.10 * (x_centers - origin_m.x)
    elev_steep[x_centers > (origin_m.x + 60.0)] = np.nan
    res_steep = solve_vertical_grading(
        parcel_boundary=parcel,
        roads=[road],
        dem_grid={"elevations_m": elev_steep, "cell_size_m": cell, "origin_x_m": ox, "origin_y_m": oy},
    )
    assert res_steep["status"] == "blocked"
    assert res_steep["reason_code"] == "ROAD_LONGITUDINAL_SLOPE_EXCEEDED"
    r_steep = res_steep["road_slopes"][0]
    assert r_steep["status"] == "blocked"
    assert r_steep["skipped_nan_segments"] > 0
    assert r_steep["partial_dem_coverage"] is True
    assert 30.0 <= r_steep["dem_coverage_pct"] <= 70.0


def test_geojson_feature_properties_honored_for_pads_and_roads():
    """Issue #3: Standard GeoJSON Feature properties MUST be read identically to flat dicts."""
    parcel = _rect_wgs84(0, 0, 140, 100)
    # 7% east slope: exceeds arterial 5.0% cap, would wrongly pass if dropped to default branch 8.0%
    pts = _slope_points(slope_x=0.07, slope_y=0.0, z0=100.0)

    pad_feature = {
        "type": "Feature",
        "geometry": _rect_wgs84(20, 20, 60, 50),
        "properties": {
            "building_id": "b_feat",
            "name": "特征台地A",
            "design_z_m": 103.0,
        },
    }
    road_feature = {
        "type": "Feature",
        "geometry": _line_wgs84([(10, 75), (120, 75)]),
        "properties": {
            "id": "r_feat",
            "name": "特征主干路",
            "road_class": "arterial",
        },
    }

    pad_flat = {
        "building_id": "b_feat",
        "name": "特征台地A",
        "geometry": _rect_wgs84(20, 20, 60, 50),
        "design_z_m": 103.0,
    }
    road_flat = {
        "id": "r_feat",
        "name": "特征主干路",
        "geometry": _line_wgs84([(10, 75), (120, 75)]),
        "road_class": "arterial",
    }

    res_feat = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_feature],
        roads=[road_feature],
        elevation_points=pts,
        design_flood_level_m=104.0,
        flood_freeboard_m=0.5,
    )
    res_flat = solve_vertical_grading(
        parcel_boundary=parcel,
        pads=[pad_flat],
        roads=[road_flat],
        elevation_points=pts,
        design_flood_level_m=104.0,
        flood_freeboard_m=0.5,
    )

    assert res_feat["status"] == "blocked"
    assert res_feat["pads"][0]["pad_id"] == "b_feat"
    assert res_feat["pads"][0]["name"] == "特征台地A"
    assert res_feat["pads"][0]["design_z_m"] == pytest.approx(103.0)
    assert res_feat["pads"][0]["flood_violation"] is True
    assert res_feat["pads"][0]["status"] == "blocked"
    assert res_feat["pads"][0]["reason_code"] == "PAD_BELOW_FLOOD_SAFETY_FLOOR"

    assert res_feat["road_slopes"][0]["road_id"] == "r_feat"
    assert res_feat["road_slopes"][0]["name"] == "特征主干路"
    assert res_feat["road_slopes"][0]["road_class"] == "arterial"
    assert res_feat["road_slopes"][0]["max_allowed_grade_pct"] == pytest.approx(5.0)
    assert res_feat["road_slopes"][0]["status"] == "blocked"
    assert res_feat["road_slopes"][0]["reason_code"] == "ROAD_LONGITUDINAL_SLOPE_EXCEEDED"

    # Parity with flat dict inputs
    assert res_feat["pads"] == res_flat["pads"]
    assert res_feat["road_slopes"] == res_flat["road_slopes"]
    assert res_feat["scene_ir_elevation_patch"] == res_flat["scene_ir_elevation_patch"]


def test_terrain_grading_store_malformed_json_rows_do_not_crash(tmp_path):
    """Issue #4: Corrupt JSON or non-dict JSON in DuckDB rows MUST safely fall back to {}."""
    project_dir = tmp_path / PID
    store = TerrainGradingStore(project_dir, PID)
    parcel = _rect_wgs84(0, 0, 100, 100)
    res = solve_vertical_grading(parcel_boundary=parcel, elevation_points=_slope_points())

    store.save_plan(request_payload={"a": 1}, result=res, plan_id="tgp_corrupt_1", title="损坏JSON行")
    store.save_plan(request_payload={"a": 2}, result=res, plan_id="tgp_non_dict_2", title="数组JSON行")

    db_file = project_dir / "harness-proposals.duckdb"
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        db.execute(
            """
            UPDATE terrain_grading_plans
            SET request_json = '{bad json',
                result_json = 'not_json_at_all',
                scene_ir_patch_json = '{unclosed'
            WHERE plan_id = 'tgp_corrupt_1'
            """
        )
        db.execute(
            """
            UPDATE terrain_grading_plans
            SET request_json = '[1, 2, 3]',
                result_json = '"just_a_string"',
                scene_ir_patch_json = 'null'
            WHERE plan_id = 'tgp_non_dict_2'
            """
        )

    sha_before = sha256(db_file.read_bytes()).hexdigest()
    listed = store.list_plans()
    assert len(listed) == 2
    by_id = {item["plan_id"]: item for item in listed}
    assert by_id["tgp_corrupt_1"]["result"] == {}
    assert by_id["tgp_corrupt_1"]["scene_ir_elevation_patch"] == {}
    assert by_id["tgp_non_dict_2"]["result"] == {}
    assert by_id["tgp_non_dict_2"]["scene_ir_elevation_patch"] == {}

    fetched_1 = store.get_plan("tgp_corrupt_1")
    assert fetched_1 is not None
    assert fetched_1["request"] == {}
    assert fetched_1["result"] == {}
    assert fetched_1["scene_ir_elevation_patch"] == {}

    fetched_2 = store.get_plan("tgp_non_dict_2")
    assert fetched_2 is not None
    assert fetched_2["request"] == {}
    assert fetched_2["result"] == {}
    assert fetched_2["scene_ir_elevation_patch"] == {}

    # Read-only 0-byte immutability preserved
    assert sha256(db_file.read_bytes()).hexdigest() == sha_before


def test_tightly_clipped_small_geotiff_and_grid_compute_finite_accurate_slope(tmp_path):
    """Issue #5: Tightly-clipped 2x2 / 3x3 DEM grid or GeoTIFF MUST yield finite accurate slope metrics."""
    # 1) Direct Horn call on 2x2 finite island surrounded by NaN margin (12% E + 5% N -> 13% slope)
    z_island = np.full((6, 6), np.nan, dtype=np.float64)
    cell = 10.0
    for r_i in range(2):
        for c_i in range(2):
            z_island[2 + r_i, 2 + c_i] = 100.0 + 0.12 * (c_i * cell) + 0.05 * (r_i * cell)
    horn = compute_horn_slope_aspect(z_island, cell_size_m=cell)
    assert horn["valid_gradient_cell_count"] == 4
    assert horn["mean_slope_pct"] == pytest.approx(13.0, abs=0.05)
    assert horn["max_slope_pct"] == pytest.approx(13.0, abs=0.05)
    assert horn["steep_area_gt25_pct"] == pytest.approx(0.0, abs=1e-6)
    expected_aspect = (np.degrees(np.arctan2(-0.12, -0.05)) + 360.0) % 360.0
    assert float(np.nanmean(horn["aspect_deg_grid"][2:4, 2:4])) == pytest.approx(expected_aspect, abs=0.2)

    # Isolated 1x1 finite cell surrounded by NaN MUST NOT fabricate 0% flat slope
    z_single = np.full((5, 5), np.nan, dtype=np.float64)
    z_single[2, 2] = 100.0
    horn_single = compute_horn_slope_aspect(z_single, cell_size_m=cell)
    assert horn_single["valid_cell_count"] == 1
    assert horn_single["valid_gradient_cell_count"] == 0
    assert horn_single["mean_slope_pct"] is None

    # 2) Tightly-clipped 2x2 GeoTIFF covering exact 2m x 2m parcel (60% E slope -> 30.96 deg > 25 deg)
    plane, origin_m = _plane_origin()
    epsg = plane.dst.to_epsg()
    assert epsg is not None
    parcel_2x2 = _rect_wgs84(0, 0, 2, 2)
    z_2x2 = np.array([[100.0, 100.6], [100.0, 100.6]], dtype=np.float32)
    tif_2x2 = _write_geotiff(
        tmp_path / "tight_2x2.tif",
        z_2x2,
        epsg=epsg,
        origin_x=origin_m.x,
        origin_y=origin_m.y + 2.0,
        dx=1.0,
        dy=1.0,
    )
    res_2x2 = solve_vertical_grading(parcel_boundary=parcel_2x2, dem_path=tif_2x2)
    assert res_2x2["status"] == "ok"
    ts2 = res_2x2["terrain_summary"]
    assert ts2["mean_slope_pct"] == pytest.approx(60.0, abs=0.5)
    assert ts2["max_slope_pct"] == pytest.approx(60.0, abs=0.5)
    assert ts2["steep_area_gt25_pct"] == pytest.approx(100.0, abs=1e-3)

    # 3) Tightly-clipped 3x3 GeoTIFF covering exact 3m x 3m parcel (12% E slope)
    parcel_3x3 = _rect_wgs84(0, 0, 3, 3)
    z_3x3 = np.array(
        [[100.0, 100.12, 100.24], [100.0, 100.12, 100.24], [100.0, 100.12, 100.24]],
        dtype=np.float32,
    )
    tif_3x3 = _write_geotiff(
        tmp_path / "tight_3x3.tif",
        z_3x3,
        epsg=epsg,
        origin_x=origin_m.x,
        origin_y=origin_m.y + 3.0,
        dx=1.0,
        dy=1.0,
    )
    res_3x3 = solve_vertical_grading(parcel_boundary=parcel_3x3, dem_path=tif_3x3)
    assert res_3x3["status"] == "ok"
    ts3 = res_3x3["terrain_summary"]
    assert ts3["mean_slope_pct"] == pytest.approx(12.0, abs=0.5)
    assert ts3["max_slope_pct"] == pytest.approx(12.0, abs=0.5)
    assert ts3["steep_area_gt25_pct"] == pytest.approx(0.0, abs=1e-3)


def test_defensive_hygiene_null_projected_pad_raises_value_error(monkeypatch):
    """Issue #6a: If pad projection yields None (_extract_polygonal -> None), MUST raise ValueError upfront."""
    import desktop.backend.harness_engineering.vertical_grading as vg

    parcel = _rect_wgs84(0, 0, 120, 100)
    pad = {"id": "collapse_pad", "geometry": _rect_wgs84(20, 20, 40, 40)}
    real_extract = vg._extract_polygonal
    calls = {"n": 0}

    def _collapse_second(geom):
        calls["n"] += 1
        # First call is parcel_proj (must succeed), second call is pad proj_geom -> returns None
        if calls["n"] == 2:
            return None
        return real_extract(geom)

    monkeypatch.setattr(vg, "_extract_polygonal", _collapse_second)
    with pytest.raises(ValueError, match="collapse_pad|有效多边形|面积"):
        solve_vertical_grading(parcel_boundary=parcel, pads=[pad], elevation_points=_slope_points())


def test_defensive_hygiene_none_road_geometry_and_duplicate_pad_id_raise_value_error():
    """Issue #6b & #6c: roads=[{'id':'r1','geometry':None}] and duplicate explicit pad_id MUST raise ValueError."""
    parcel = _rect_wgs84(0, 0, 160, 160)
    pts = _slope_points(slope_x=0.10, slope_y=0.0, z0=100.0)

    # 1) roads with geometry=None raises ValueError (consistent with pads)
    with pytest.raises(ValueError):
        solve_vertical_grading(
            parcel_boundary=parcel,
            roads=[{"id": "r1", "geometry": None}],
            elevation_points=pts,
        )

    # 2) Duplicate explicit pad_id raises ValueError so scene_ir_elevation_patch is never silently overwritten
    with pytest.raises(ValueError, match="DUPLICATE_PAD_ID|重复"):
        solve_vertical_grading(
            parcel_boundary=parcel,
            pads=[
                {"id": "dup_b1", "geometry": _rect_wgs84(10, 10, 30, 30)},
                {"id": "dup_b1", "geometry": _rect_wgs84(40, 40, 60, 60)},
            ],
            elevation_points=pts,
        )
    with pytest.raises(ValueError, match="DUPLICATE_PAD_ID|重复"):
        solve_vertical_grading(
            parcel_boundary=parcel,
            pads=[
                {"id": "dup_b2", "geometry": _rect_wgs84(10, 10, 30, 30)},
                {"type": "Feature", "geometry": _rect_wgs84(40, 40, 60, 60), "properties": {"building_id": "dup_b2"}},
            ],
            elevation_points=pts,
        )


def test_defensive_hygiene_sharp_corner_retaining_wall_vertices_never_skipped():
    """Issue #6d: Perimeter wall sampling MUST include every exterior & interior ring vertex."""
    # Polygon with long west edge at x=180 (y in [50, 455]) and narrow protruding tooth to (210, 252.5).
    # Perimeter ~= 865m -> uniform 256 samples has step ~3.38m and skips the exact tooth tip!
    # z(x) = 100 + 0.205 * (x - 180), design_z_m = 100.0:
    # - Everywhere along base (x=180): wall = 0.0m
    # - At exact tooth tip (x=210): wall = 6.15m (> 6.0m limit -> MUST block!)
    # - Even 1.0m back along the tooth edge: wall <= 5.94m (< 6.0m -> uniform linspace misses it!)
    big_parcel = _rect_wgs84(0, 0, 500, 500)
    plane, origin_m = _plane_origin()
    cell = 5.0
    ox, oy = origin_m.x - 20.0, origin_m.y - 20.0
    _, cc = np.indices((110, 110), dtype=np.float64)
    x_c = ox + (cc + 0.5) * cell
    elev_ramp = 100.0 + 0.205 * (x_c - (origin_m.x + 180.0))

    tooth_pad = {
        "id": "sharp_corner_pad",
        "geometry": _poly_wgs84([
            (180, 50),
            (180, 250),
            (210, 252.5),
            (180, 255),
            (180, 455),
            (175, 455),
            (175, 50),
        ]),
        "design_z_m": 100.0,
    }
    res_tooth = solve_vertical_grading(
        parcel_boundary=big_parcel,
        pads=[tooth_pad],
        dem_grid={"elevations_m": elev_ramp, "cell_size_m": cell, "origin_x_m": ox, "origin_y_m": oy},
        max_retaining_wall_m=6.0,
    )
    assert res_tooth["status"] == "blocked"
    assert res_tooth["reason_code"] == "RETAINING_WALL_HEIGHT_EXCEEDED"
    assert res_tooth["pads"][0]["retaining_wall_exceeded"] is True
    assert res_tooth["pads"][0]["max_retaining_wall_m_actual"] >= 6.10


def test_north_south_sloped_geotiff_multilinestring_and_short_road(tmp_path):
    """Issue #6 extra coverage: y_increases_down=True, N-S sloped GeoTIFF, MultiLineString road, and <10m short road."""
    # 1) Direct compute_horn_slope_aspect with y_increases_down=True (north-down raster)
    cell = 5.0
    rr, _ = np.indices((16, 16), dtype=np.float64)
    # Row 0 is North: decreasing z with row => North-rising => downhill faces South (180 deg)
    z_north_high = 200.0 - 0.15 * rr * cell
    res_nh = compute_horn_slope_aspect(z_north_high, cell_size_m=cell, y_increases_down=True)
    assert res_nh["mean_slope_pct"] == pytest.approx(15.0, abs=0.05)
    assert float(np.nanmean(res_nh["aspect_deg_grid"][2:-2, 2:-2])) == pytest.approx(180.0, abs=0.5)

    # Row 0 is North: increasing z with row => South-rising => downhill faces North (0 deg)
    z_south_high = 100.0 + 0.15 * rr * cell
    res_sh = compute_horn_slope_aspect(z_south_high, cell_size_m=cell, y_increases_down=True)
    assert res_sh["mean_slope_pct"] == pytest.approx(15.0, abs=0.05)
    # Aspect near 0/360 deg: check circular distance to 0 deg
    asp = res_sh["aspect_deg_grid"][2:-2, 2:-2]
    circ_err = np.minimum(asp, 360.0 - asp)
    assert float(np.nanmean(circ_err)) < 0.5

    # 2) Real North-South sloped UTM GeoTIFF (z = 100 + 0.12 * (y - origin_m.y))
    parcel = _rect_wgs84(0, 0, 120, 100)
    plane, origin_m = _plane_origin()
    epsg = plane.dst.to_epsg()
    assert epsg is not None
    g_cell = 2.0
    nrows, ncols = 80, 90
    west_x = origin_m.x - 20.0
    north_y = origin_m.y + 130.0
    y_centers = north_y - (np.arange(nrows, dtype=np.float32) + 0.5) * g_cell
    z_ns = np.tile((100.0 + 0.12 * (y_centers - origin_m.y))[:, None], (1, ncols)).astype(np.float32)
    ns_tif = _write_geotiff(
        tmp_path / "ns_slope_12pct.tif",
        z_ns,
        epsg=epsg,
        origin_x=west_x,
        origin_y=north_y,
        dx=g_cell,
        dy=g_cell,
    )

    # MultiLineString road: Leg 1 is flat E-W (40m, 0% -> drainage warning), Leg 2 is steep N-S (40m, 12% -> blocked)
    leg_ew = _line_wgs84([(20, 20), (60, 20)])["coordinates"]
    leg_ns = _line_wgs84([(80, 20), (80, 60)])["coordinates"]
    multi_road = {
        "id": "rd_multi",
        "geometry": {"type": "MultiLineString", "coordinates": [leg_ew, leg_ns]},
        "road_class": "collector",
    }
    # Short road (< 10m default step, 5m N-S on 12% slope)
    short_road = {
        "id": "rd_short_5m",
        "geometry": _line_wgs84([(40, 40), (40, 45)]),
        "road_class": "branch",
    }

    res = solve_vertical_grading(
        parcel_boundary=parcel,
        roads=[multi_road, short_road],
        dem_path=ns_tif,
    )
    assert res["status"] == "blocked"
    assert res["terrain_summary"]["mean_slope_pct"] == pytest.approx(12.0, abs=0.5)
    rmap = {r["road_id"]: r for r in res["road_slopes"]}

    assert rmap["rd_multi"]["length_m"] == pytest.approx(80.0, abs=1.0)
    assert rmap["rd_multi"]["max_grade_pct"] == pytest.approx(12.0, abs=0.5)
    assert rmap["rd_multi"]["min_grade_pct"] < MIN_DRAINAGE_GRADE_PCT
    assert rmap["rd_multi"]["status"] == "blocked"
    assert any(w["code"] == "DRAINAGE_SLOPE_TOO_FLAT" and w["road_id"] == "rd_multi" for w in res["warnings"])

    assert rmap["rd_short_5m"]["length_m"] == pytest.approx(5.0, abs=0.2)
    assert rmap["rd_short_5m"]["sampled_segment_count"] == 1
    assert rmap["rd_short_5m"]["max_grade_pct"] == pytest.approx(12.0, abs=0.5)
    assert rmap["rd_short_5m"]["status"] == "blocked"


def test_dem_path_blocks_unc_device_drive_relative_before_fs_syscalls_and_hardlinks(tmp_path: Path, monkeypatch) -> None:
    import os
    from desktop.backend.harness_engineering.tool_pack import _resolve_project_dem_path

    proj_dir = tmp_path / "proj_dem_guard"
    proj_dir.mkdir()
    outside_tif = tmp_path / "outside_secret.tif"
    outside_tif.write_bytes(b"fake-dem-bytes")

    # 1. Hardlink inside project pointing to outside file MUST be rejected via st_nlink != 1
    hardlink_tif = proj_dir / "linked_dem.tif"
    os.link(outside_tif, hardlink_tif)
    assert hardlink_tif.stat().st_nlink >= 2
    with pytest.raises(ValueError, match="DEM_PATH_HARDLINK_FORBIDDEN"):
        _validate_dem_path(hardlink_tif, allowed_root=proj_dir)

    # Regular file with st_nlink == 1 inside proj_dir succeeds
    normal_tif = proj_dir / "ok_dem.tif"
    normal_tif.write_bytes(b"normal-dem-bytes")
    assert _validate_dem_path(normal_tif, allowed_root=proj_dir) == normal_tif.resolve()

    # 2. UNC, Windows device paths, and drive-relative paths MUST be rejected BEFORE ANY FS syscall
    def _forbidden_syscall(*_args, **_kwargs):
        raise AssertionError("Filesystem syscall executed on forbidden UNC/device/drive-relative DEM path!")

    monkeypatch.setattr(Path, "is_symlink", _forbidden_syscall)
    monkeypatch.setattr(Path, "is_junction", _forbidden_syscall)
    monkeypatch.setattr(Path, "resolve", _forbidden_syscall)
    monkeypatch.setattr(Path, "stat", _forbidden_syscall)
    monkeypatch.setattr(Path, "exists", _forbidden_syscall)

    for unc_or_dev in (
        r"\\attacker.invalid\share\dem.tif",
        "//attacker.invalid/share/dem.tif",
        r"\/attacker.invalid\share\dem.tif",
        r"\\?\C:\Windows\System32\drivers\etc\hosts",
        r"\\.\pipe\named_pipe",
    ):
        with pytest.raises(ValueError, match="DEM_PATH_UNC_FORBIDDEN"):
            _validate_dem_path(unc_or_dev, allowed_root=proj_dir)
        with pytest.raises(ValueError, match="DEM_PATH_UNC_FORBIDDEN"):
            _resolve_project_dem_path(unc_or_dev, proj_dir)

    for drive_rel in ("C:relative.tif", "d:sub\\dem.tif"):
        with pytest.raises(ValueError, match="DEM_PATH_DRIVE_RELATIVE_FORBIDDEN"):
            _validate_dem_path(drive_rel, allowed_root=proj_dir)
        with pytest.raises(ValueError, match="DEM_PATH_DRIVE_RELATIVE_FORBIDDEN"):
            _resolve_project_dem_path(drive_rel, proj_dir)
