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
from pathlib import Path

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
