"""TDD tests for L6-C Task 2: Spatial Hydrology (D8 + PySWMM5), Wind FAI & LCP Corridors,
and Municipal Utilities Capacity + NIMBY Siting.

Imports strictly from `desktop.backend.harness_engineering.spatial_fields` and
`desktop.backend.harness_engineering.municipal_capacity`.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import duckdb
import pytest

from desktop.backend.harness_engineering.municipal_capacity import (
    MUNICIPAL_CAPACITY_REV,
    MunicipalCapacityStore,
    audit_municipal_capacity,
    check_municipal_nimby_siting,
    solve_municipal_capacity_and_nimby,
)
from desktop.backend.harness_engineering.spatial_fields import (
    SPATIAL_HYDROLOGY_REV,
    WIND_VENTILATION_REV,
    SpatialFieldSimulationStore,
    solve_spatial_sponge_hydrology,
    solve_wind_ventilation_corridor,
)
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _db_path, _init_tables


# ---------------------------------------------------------------------------
# Metric-to-WGS84 Local Helper (Anchored at Changchun: 125.3235 E, 43.8171 N)
# ---------------------------------------------------------------------------
_ORIGIN_LON = 125.3235
_ORIGIN_LAT = 43.8171
_M_PER_DEG_LAT = 111_132.0
_M_PER_DEG_LON = 111_320.0 * math.cos(math.radians(_ORIGIN_LAT))


def _xy_to_lonlat(x_m: float, y_m: float) -> list[float]:
    return [
        round(_ORIGIN_LON + x_m / _M_PER_DEG_LON, 7),
        round(_ORIGIN_LAT + y_m / _M_PER_DEG_LAT, 7),
    ]


def _rect_poly(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [[
            _xy_to_lonlat(x0, y0),
            _xy_to_lonlat(x1, y0),
            _xy_to_lonlat(x1, y1),
            _xy_to_lonlat(x0, y1),
            _xy_to_lonlat(x0, y0),
        ]],
    }


def _point_geom(x_m: float, y_m: float) -> dict[str, Any]:
    return {"type": "Point", "coordinates": _xy_to_lonlat(x_m, y_m)}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_bowl_dem(nrows: int = 20, ncols: int = 20) -> list[list[float]]:
    """North-up 2D elevation grid with outer rim ~14.5m and closed central-south bowl ~11.0m."""
    grid: list[list[float]] = []
    cy, cx = 11.5, 9.5
    for r in range(nrows):
        row: list[float] = []
        for c in range(ncols):
            dist = math.hypot((r - cy) / 7.0, (c - cx) / 7.0)
            z = 11.0 + 3.5 * min(1.0, dist * dist)
            row.append(round(z, 3))
        grid.append(row)
    return grid


def _make_sloped_dem(nrows: int = 16, ncols: int = 16) -> list[list[float]]:
    """Clean north-to-south draining slope (no closed depressions)."""
    grid: list[list[float]] = []
    for r in range(nrows):
        row = [round(20.0 - 0.35 * r + 0.02 * c, 3) for c in range(ncols)]
        grid.append(row)
    return grid


# ---------------------------------------------------------------------------
# 1. Spatial Hydrology (D8 Inundation + Multi-Subcatchment PySWMM5)
# ---------------------------------------------------------------------------
def test_spatial_hydrology_missing_dem_and_slopes_returns_insufficient_data() -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)
    res = solve_spatial_sponge_hydrology(parcel)

    assert res["operator_rev"] == SPATIAL_HYDROLOGY_REV
    assert res["status"] == "insufficient_data"
    assert res["reason_code"] == "MISSING_DEM_OR_SUBCATCHMENTS"
    assert "dem_or_subcatchment_slopes" in res["missing_inputs"]
    assert res["engine_backend"] is None
    assert res["annual_runoff_control_rate_pct"] is None
    assert res["pre_dev_peak_discharge_m3_s"] is None
    assert res["post_dev_peak_discharge_m3_s"] is None
    assert res["lid_mitigated_peak_discharge_m3_s"] is None
    assert res["required_detention_storage_m3"] is None
    assert res["inundation_hotspots"] == []


def test_spatial_hydrology_d8_bowl_inundation_and_pyswmm_multi_subcatchment() -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)
    buildings = [
        {"id": "b1", "geometry": _rect_poly(20.0, 20.0, 85.0, 85.0)},
        {"id": "b2", "geometry": _rect_poly(110.0, 25.0, 175.0, 90.0)},
        {"id": "b3", "geometry": _rect_poly(40.0, 115.0, 155.0, 170.0)},
    ]
    roads = [
        {"id": "r1", "geometry": _rect_poly(0.0, 90.0, 200.0, 110.0)},
        {"id": "r2", "geometry": _rect_poly(90.0, 0.0, 108.0, 200.0)},
    ]
    bowl_grid = {"z": _make_bowl_dem(20, 20), "origin": "north_up"}

    base = solve_spatial_sponge_hydrology(
        parcel,
        buildings=buildings,
        roads=roads,
        dem_grid=bowl_grid,
        lid_ratios={"bioretention_pct": 0.0, "permeable_paving_pct": 0.0, "green_roof_pct": 0.0},
        design_storm_mm=80.0,
        storm_duration_hr=2.0,
        target_control_rate_pct=75.0,
    )

    assert base["engine_backend"] == "pyswmm_multi_subcatchment"
    assert 2 <= base["subcatchment_count"] <= 16
    assert len(base["subcatchments"]) == base["subcatchment_count"]
    assert base["post_dev_peak_discharge_m3_s"] > base["pre_dev_peak_discharge_m3_s"] > 0.0
    assert len(base["inundation_hotspots"]) >= 1
    assert any(h["max_pond_depth_m"] >= 0.5 for h in base["inundation_hotspots"])
    assert base["status"] == "blocked"
    assert base["reason_code"] in ("RUNOFF_CONTROL_BELOW_TARGET", "INUNDATION_HOTSPOT_RISK")

    overlay_layers = {
        (f.get("properties") or {}).get("layer")
        for f in (base["overlay_geojson"].get("features") or [])
    }
    assert "inundation_hotspot" in overlay_layers
    assert "runoff_flow_path" in overlay_layers

    # Apply LID measures -> higher annual runoff control rate, lower peak discharge, lower required detention
    mitigated = solve_spatial_sponge_hydrology(
        parcel,
        buildings=buildings,
        roads=roads,
        dem_grid=bowl_grid,
        lid_ratios={"bioretention_pct": 25.0, "permeable_paving_pct": 40.0, "green_roof_pct": 50.0},
        design_storm_mm=80.0,
        storm_duration_hr=2.0,
        target_control_rate_pct=75.0,
    )
    assert mitigated["engine_backend"] == "pyswmm_multi_subcatchment"
    assert mitigated["annual_runoff_control_rate_pct"] > base["annual_runoff_control_rate_pct"]
    assert mitigated["lid_mitigated_peak_discharge_m3_s"] < base["post_dev_peak_discharge_m3_s"]
    assert mitigated["required_detention_storage_m3"] <= base["required_detention_storage_m3"]

    # Clean draining slope with strong LID achieves target control rate and zero unmitigated sinks -> ok
    sloped_ok = solve_spatial_sponge_hydrology(
        parcel,
        buildings=buildings,
        roads=roads,
        dem_grid={"z": _make_sloped_dem(16, 16), "origin": "north_up"},
        lid_ratios={"bioretention_pct": 25.0, "permeable_paving_pct": 40.0, "green_roof_pct": 40.0},
        design_storm_mm=80.0,
        storm_duration_hr=2.0,
        target_control_rate_pct=75.0,
    )
    assert sloped_ok["engine_backend"] == "pyswmm_multi_subcatchment"
    assert sloped_ok["annual_runoff_control_rate_pct"] >= 75.0
    assert sloped_ok["status"] == "ok"
    assert sloped_ok["reason_code"] == "OK"


def test_spatial_hydrology_elevation_points_and_pyswmm_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import pyswmm

    parcel = _rect_poly(0.0, 0.0, 160.0, 160.0)
    buildings = [{"id": "b1", "geometry": _rect_poly(20.0, 20.0, 100.0, 100.0)}]
    elev_points = [
        {"geometry": _point_geom(0.0, 0.0), "z_m": 10.0},
        {"geometry": _point_geom(160.0, 0.0), "z_m": 10.5},
        {"geometry": _point_geom(0.0, 160.0), "z_m": 15.0},
        {"geometry": _point_geom(160.0, 160.0), "z_m": 15.5},
        {"geometry": _point_geom(80.0, 80.0), "z_m": 12.6},
    ]

    def _boom(*_args, **_kwargs):
        raise RuntimeError("simulated pyswmm engine crash")

    monkeypatch.setattr(pyswmm, "Simulation", _boom)

    res = solve_spatial_sponge_hydrology(
        parcel,
        buildings=buildings,
        elevation_points=elev_points,
        lid_ratios={"bioretention_pct": 18.0, "permeable_paving_pct": 25.0, "green_roof_pct": 20.0},
        design_storm_mm=80.0,
        storm_duration_hr=2.0,
        target_control_rate_pct=75.0,
    )

    assert res["engine_backend"] == "builtin_scs_cn_routing"
    assert 2 <= res["subcatchment_count"] <= 16
    assert res["post_dev_peak_discharge_m3_s"] > res["pre_dev_peak_discharge_m3_s"] > 0.0
    assert res["lid_mitigated_peak_discharge_m3_s"] < res["post_dev_peak_discharge_m3_s"]
    assert res["annual_runoff_control_rate_pct"] is not None


def test_spatial_hydrology_explicit_subcatchments_without_dem() -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 100.0)
    subcatchments = [
        {"id": "sub_w", "geometry": _rect_poly(0.0, 0.0, 100.0, 100.0), "slope_pct": 1.8, "imperv_pct": 65.0},
        {"id": "sub_e", "geometry": _rect_poly(100.0, 0.0, 200.0, 100.0), "slope_pct": 1.2, "imperv_pct": 55.0},
    ]
    res = solve_spatial_sponge_hydrology(
        parcel,
        subcatchments=subcatchments,
        lid_ratios={"bioretention_pct": 20.0, "permeable_paving_pct": 30.0, "green_roof_pct": 20.0},
        design_storm_mm=60.0,
        target_control_rate_pct=70.0,
    )
    assert res["engine_backend"] == "pyswmm_multi_subcatchment"
    assert res["subcatchment_count"] == 2
    assert {s["id"] for s in res["subcatchments"]} == {"sub_w", "sub_e"}


# ---------------------------------------------------------------------------
# 2. Prevailing-Wind Frontal Area Index (FAI) & LCP Ventilation Corridors
# ---------------------------------------------------------------------------
def test_wind_ventilation_missing_wind_rose_returns_insufficient_data() -> None:
    buildings = [{"id": "b1", "geometry": _rect_poly(20.0, 60.0, 120.0, 80.0), "height_m": 60.0}]
    res = solve_wind_ventilation_corridor(buildings)

    assert res["operator_rev"] == WIND_VENTILATION_REV
    assert res["status"] == "insufficient_data"
    assert res["reason_code"] == "MISSING_WIND_ROSE"
    assert "wind_rose_or_prevailing_wind_dir_deg" in res["missing_inputs"]
    assert res["mean_fai"] is None
    assert res["max_fai"] is None
    assert res["stagnation_cell_count"] is None
    assert res["corridors"] == []


def test_wind_ventilation_fai_solid_wall_blocked_vs_staggered_corridor_ok() -> None:
    parcel = _rect_poly(0.0, 0.0, 150.0, 150.0)

    # Case A: Solid 60m tall east-west slab perpendicular to southerly wind (180 deg)
    wall_buildings = [
        {"id": "wall_slab_1", "geometry": _rect_poly(15.0, 65.0, 135.0, 85.0), "height_m": 60.0},
    ]
    blocked_res = solve_wind_ventilation_corridor(
        wall_buildings,
        parcel_boundary=parcel,
        prevailing_wind_dir_deg=180.0,
        cell_size_m=50.0,
    )

    assert blocked_res["status"] == "blocked"
    assert blocked_res["reason_code"] == "WIND_VENTILATION_BLOCKED"
    assert blocked_res["max_fai"] > 0.50
    assert blocked_res["stagnation_cell_count"] >= 1
    assert blocked_res["ventilation_tier"] == "wind_blocking"
    assert "wall_slab_1" in blocked_res["wind_blocking_building_ids"]
    assert len(blocked_res["corridors"]) >= 1

    layers = {
        (f.get("properties") or {}).get("layer")
        for f in (blocked_res["overlay_geojson"].get("features") or [])
    }
    assert "fai_wind_cell" in layers
    assert "ventilation_corridor" in layers

    # Verify conservation of frontal area across cells (no double-counting when slab spans multiple cells)
    cell_feats = [
        f for f in blocked_res["overlay_geojson"]["features"]
        if (f.get("properties") or {}).get("layer") == "fai_wind_cell"
    ]
    total_cell_af = sum(
        float(f["properties"]["fai"]) * float(f["properties"]["cell_area_m2"])
        for f in cell_feats
    )
    expected_af = 120.0 * 60.0  # 120m span perpendicular to 180 deg * 60m height
    assert total_cell_af == pytest.approx(expected_af, rel=0.05)

    # Case B: Staggered low-rise towers leaving a clear north-south corridor -> smooth & ok
    staggered_buildings = [
        {"id": "t_w1", "geometry": _rect_poly(8.0, 15.0, 30.0, 40.0), "height_m": 18.0},
        {"id": "t_w2", "geometry": _rect_poly(10.0, 100.0, 32.0, 125.0), "height_m": 18.0},
        {"id": "t_e1", "geometry": _rect_poly(118.0, 20.0, 140.0, 45.0), "height_m": 18.0},
        {"id": "t_e2", "geometry": _rect_poly(118.0, 105.0, 140.0, 130.0), "height_m": 18.0},
    ]
    open_res = solve_wind_ventilation_corridor(
        staggered_buildings,
        parcel_boundary=parcel,
        wind_rose=[{"dir_deg": 180.0, "freq_pct": 70.0}, {"dir_deg": 202.5, "freq_pct": 30.0}],
        cell_size_m=50.0,
    )

    assert open_res["status"] == "ok"
    assert open_res["reason_code"] == "OK"
    assert open_res["mean_fai"] < 0.35
    assert open_res["max_fai"] <= 0.50
    assert open_res["stagnation_cell_count"] == 0
    assert open_res["ventilation_tier"] == "smooth"
    assert len(open_res["corridors"]) >= 1
    primary = open_res["corridors"][0]
    assert primary["geometry"]["type"] == "LineString"
    assert len(primary["geometry"]["coordinates"]) >= 3
    assert primary["length_m"] > 80.0


# ---------------------------------------------------------------------------
# 3. Municipal Utilities Capacity & NIMBY Facility Siting
# ---------------------------------------------------------------------------
def test_municipal_capacity_changchun_zone_i_heating_missing_supply_and_overflow() -> None:
    gfa = {"residential": 80_000.0, "commercial": 20_000.0, "public_service": 5_000.0}

    # Missing upstream supply -> exact computed demands + capacity_balance.status == "insufficient_data"
    no_supply = audit_municipal_capacity(gfa, climate_zone="I")
    assert no_supply["operator_rev"] == MUNICIPAL_CAPACITY_REV
    assert no_supply["heating_applicable"] is True
    demands = no_supply["demands"]
    assert demands["district_heating_load_mw"] == pytest.approx(
        (80_000.0 * 42.0 + 20_000.0 * 65.0 + 5_000.0 * 55.0) / 1_000_000.0,
        rel=1e-4,
    )
    assert demands["water_demand_m3_day"] > 0.0
    assert demands["sewage_discharge_m3_day"] == pytest.approx(0.85 * demands["water_demand_m3_day"], rel=1e-4)
    assert demands["electric_load_kw"] > 0.0
    assert no_supply["capacity_balance"]["status"] == "insufficient_data"
    assert no_supply["status"] == "insufficient_data"
    assert len(no_supply["missing_inputs"]) == 4

    # Upstream electric capacity overflow -> blocked (UTILITY_CAPACITY_EXCEEDED)
    overflow = audit_municipal_capacity(
        gfa,
        climate_zone="I",
        available_capacities={
            "water_m3_day": 2_000.0,
            "sewage_m3_day": 1_800.0,
            "electric_kw": 1_500.0,  # far below ~4293.75 kW demand
            "heating_mw": 10.0,
        },
    )
    assert overflow["status"] == "blocked"
    assert overflow["reason_code"] == "UTILITY_CAPACITY_EXCEEDED"
    assert overflow["capacity_balance"]["status"] == "blocked"
    assert overflow["capacity_balance"]["electric"]["status"] == "blocked"
    assert overflow["capacity_balance"]["water"]["status"] == "ok"

    # Adequate capacity across all utilities -> ok
    adequate = audit_municipal_capacity(
        gfa,
        climate_zone="I",
        available_capacities={
            "water_m3_day": 2_000.0,
            "sewage_m3_day": 1_800.0,
            "electric_kw": 8_000.0,
            "heating_mw": 10.0,
        },
    )
    assert adequate["status"] == "ok"
    assert adequate["reason_code"] == "OK"
    assert adequate["capacity_balance"]["status"] == "ok"

    # Non-heating southern zone (IV) marks heating not_applicable and does not require heating_mw
    warm = audit_municipal_capacity(
        gfa,
        climate_zone="IV",
        available_capacities={"water_m3_day": 2_000.0, "sewage_m3_day": 1_800.0, "electric_kw": 8_000.0},
    )
    assert warm["heating_applicable"] is False
    assert warm["demands"]["district_heating_load_mw"] is None
    assert warm["capacity_balance"]["heating"]["status"] == "not_applicable"
    assert warm["status"] == "ok"


def test_municipal_nimby_waste_station_violation_and_fire_station_coverage_gap() -> None:
    receptors = [
        {"id": "res_1", "kind": "residential", "name": "住宅1号楼", "geometry": _rect_poly(0.0, 0.0, 40.0, 20.0)},
        {"id": "kdg_1", "kind": "kindergarten", "name": "配建幼儿园", "geometry": _rect_poly(120.0, 0.0, 150.0, 25.0)},
    ]

    # Waste transfer station 8m from residential (< 15m small requirement) -> NIMBY_BUFFER_VIOLATION
    close_facilities = [
        {"id": "wts_1", "kind": "waste_transfer_station", "scale": "small", "geometry": _rect_poly(48.0, 0.0, 60.0, 12.0)},
    ]
    nimby_blocked = check_municipal_nimby_siting(close_facilities, receptors)
    assert nimby_blocked["status"] == "blocked"
    assert nimby_blocked["reason_code"] == "NIMBY_BUFFER_VIOLATION"
    assert len(nimby_blocked["violations"]) >= 1
    assert nimby_blocked["violations"][0]["distance_m"] == pytest.approx(8.0, abs=0.25)
    assert nimby_blocked["violations"][0]["required_m"] == pytest.approx(15.0, abs=1e-6)
    conflict_layers = {
        (f.get("properties") or {}).get("layer")
        for f in (nimby_blocked["overlay_geojson"].get("features") or [])
    }
    assert "nimby_buffer_conflict" in conflict_layers

    # Safe waste transfer station (25m away) + fire station > 2500m away -> FIRE_STATION_COVERAGE_GAP
    far_fire_facilities = [
        {"id": "wts_ok", "kind": "waste_transfer_station", "scale": "small", "geometry": _rect_poly(65.0, 0.0, 77.0, 12.0)},
        {"id": "fs_far", "kind": "fire_station", "geometry": _point_geom(3_200.0, 0.0)},
    ]
    fire_gap = check_municipal_nimby_siting(
        far_fire_facilities,
        receptors,
        parcels=[{"id": "parcel_a", "geometry": _rect_poly(0.0, 0.0, 150.0, 100.0)}],
    )
    assert fire_gap["status"] == "blocked"
    assert fire_gap["reason_code"] == "FIRE_STATION_COVERAGE_GAP"

    # Unified orchestrator combines capacity & NIMBY cleanly
    combined = solve_municipal_capacity_and_nimby(
        {"residential": 60_000.0, "commercial": 10_000.0},
        climate_zone="I",
        available_capacities={"water_m3_day": 1_500.0, "sewage_m3_day": 1_300.0, "electric_kw": 6_000.0, "heating_mw": 8.0},
        facilities=[
            {"id": "wts_ok", "kind": "waste_transfer_station", "scale": "small", "geometry": _rect_poly(65.0, 0.0, 77.0, 12.0)},
            {"id": "fs_near", "kind": "fire_station", "geometry": _point_geom(900.0, 0.0)},
        ],
        receptors=receptors,
        parcels=[{"id": "parcel_a", "geometry": _rect_poly(0.0, 0.0, 150.0, 100.0)}],
    )
    assert combined["status"] == "ok"
    assert combined["reason_code"] == "OK"
    assert combined["capacity_audit"]["status"] == "ok"
    assert combined["nimby_siting"]["status"] == "ok"


# ---------------------------------------------------------------------------
# 4. DuckDB Stores: 0-Byte Read-Only SHA-256 Immutability & 409 Duplicate Guard
# ---------------------------------------------------------------------------
def test_stores_readonly_sha256_immutability_and_duplicate_id_guard(tmp_path: Path) -> None:
    proj_dir = tmp_path / "proj_l6c_t2"
    proj_dir.mkdir(parents=True, exist_ok=True)
    db_file = _db_path(proj_dir)

    sf_store = SpatialFieldSimulationStore(proj_dir, "proj_l6c_t2")
    mc_store = MunicipalCapacityStore(proj_dir, "proj_l6c_t2")

    # Reading before DB exists must NOT create harness-proposals.duckdb
    assert sf_store.list_simulations() == []
    assert sf_store.get_simulation("nonexistent") is None
    assert mc_store.list_audits() == []
    assert mc_store.get_audit("nonexistent") is None
    assert not db_file.exists()

    # Seed DB with only base SP1 tables (no L6-C tables yet)
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        _init_tables(db)
    sha_before_missing_table_reads = _sha256_file(db_file)

    assert sf_store.list_simulations() == []
    assert sf_store.get_simulation("sim_missing") is None
    assert mc_store.list_audits() == []
    assert mc_store.get_audit("aud_missing") is None
    assert _sha256_file(db_file) == sha_before_missing_table_reads

    # Save valid simulation & audit records
    saved_sim = sf_store.save_simulation(
        simulation_kind="wind_ventilation",
        simulation_id="sim_wind_01",
        request_payload={"prevailing_wind_dir_deg": 180.0},
        result={"status": "ok", "reason_code": "OK", "operator_rev": WIND_VENTILATION_REV, "mean_fai": 0.18},
    )
    assert saved_sim["simulation_id"] == "sim_wind_01"

    saved_aud = mc_store.save_audit(
        audit_id="aud_muni_01",
        request_payload={"climate_zone": "I"},
        result={"status": "ok", "reason_code": "OK", "operator_rev": MUNICIPAL_CAPACITY_REV},
    )
    assert saved_aud["audit_id"] == "aud_muni_01"

    # Duplicate IDs raise StoreError with HTTP 409
    with pytest.raises(StoreError) as exc_sim:
        sf_store.save_simulation(
            simulation_kind="wind_ventilation",
            simulation_id="sim_wind_01",
            request_payload={},
            result={"status": "ok"},
        )
    assert exc_sim.value.status_code == 409

    with pytest.raises(StoreError) as exc_aud:
        mc_store.save_audit(
            audit_id="aud_muni_01",
            request_payload={},
            result={"status": "ok"},
        )
    assert exc_aud.value.status_code == 409

    # Read-only SHA-256 immutability after populated reads
    sha_after_writes = _sha256_file(db_file)
    assert len(sf_store.list_simulations()) == 1
    assert len(sf_store.list_simulations(simulation_kind="wind_ventilation")) == 1
    assert len(sf_store.list_simulations(simulation_kind="spatial_hydrology")) == 0
    assert sf_store.get_simulation("sim_wind_01")["result"]["mean_fai"] == 0.18
    assert len(mc_store.list_audits()) == 1
    assert mc_store.get_audit("aud_muni_01")["result"]["status"] == "ok"
    assert _sha256_file(db_file) == sha_after_writes


def test_spatial_hydrology_geotiff_dem_and_oversized_grid_downsampling(tmp_path: Path) -> None:
    import json
    import numpy as np
    from PIL import Image
    from PIL.TiffImagePlugin import ImageFileDirectory_v2
    from pyproj import Transformer

    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)
    # Build a real single-band float32 EPSG:32651 GeoTIFF covering Changchun parcel
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32651", always_xy=True)
    x0, y0 = to_utm.transform(_ORIGIN_LON - 0.002, _ORIGIN_LAT - 0.002)
    x1, y1 = to_utm.transform(_ORIGIN_LON + 0.005, _ORIGIN_LAT + 0.005)
    nrows, ncols = 32, 32
    dx = (x1 - x0) / ncols
    dy = (y1 - y0) / nrows
    # Sloped surface descending south
    z_arr = np.linspace(25.0, 15.0, nrows, dtype=np.float32)[:, None] * np.ones((1, ncols), dtype=np.float32)

    tif_path = tmp_path / "synthetic_dem.tif"
    ifd = ImageFileDirectory_v2()
    ifd[33550] = (float(dx), float(dy), 0.0)  # ModelPixelScaleTag
    ifd[33922] = (0.0, 0.0, 0.0, float(x0), float(y1), 0.0)  # ModelTiepointTag (UL corner)
    # GeoKeyDirectoryTag: Projected CRS (1024=1), PixelIsArea (1025=1), EPSG:32651 (3072=32651)
    ifd[34735] = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32651)
    Image.fromarray(z_arr).save(tif_path, format="TIFF", tiffinfo=ifd)

    res_tif = solve_spatial_sponge_hydrology(
        parcel,
        buildings=[{"id": "b1", "geometry": _rect_poly(30.0, 30.0, 110.0, 110.0)}],
        dem_path=tif_path,
        lid_ratios={"bioretention_pct": 25.0, "permeable_paving_pct": 35.0, "green_roof_pct": 30.0},
    )
    assert res_tif["terrain_source"] == "dem_geotiff"
    assert res_tif["engine_backend"] == "pyswmm_multi_subcatchment"
    assert res_tif["status"] == "ok"
    json.dumps(res_tif, allow_nan=False)

    # Oversized 110x110 dem_grid downsamples cleanly <= 96x96
    big_grid = [[round(20.0 - 0.05 * r, 3) for _ in range(110)] for r in range(110)]
    res_big = solve_spatial_sponge_hydrology(
        parcel,
        dem_grid={"z": big_grid, "origin": "north_up"},
        lid_ratios={"bioretention_pct": 20.0, "permeable_paving_pct": 30.0, "green_roof_pct": 20.0},
    )
    assert res_big["engine_backend"] == "pyswmm_multi_subcatchment"
    assert res_big["status"] == "ok"


def test_wind_ventilation_diagonal_wind_and_40x40_grid_clamping() -> None:
    import json
    import time

    # 2400m x 2400m site with 50m cell request -> auto-clamped <= 40 x 40
    large_parcel = _rect_poly(0.0, 0.0, 2400.0, 2400.0)
    buildings = [
        {"id": f"b_{i}", "geometry": _rect_poly(200.0 + i * 350.0, 400.0 + i * 250.0, 240.0 + i * 350.0, 440.0 + i * 250.0), "height_m": 24.0}
        for i in range(5)
    ]
    t0 = time.perf_counter()
    res = solve_wind_ventilation_corridor(
        buildings,
        parcel_boundary=large_parcel,
        prevailing_wind_dir_deg=135.0,
        cell_size_m=50.0,
    )
    elapsed_5_ms = (time.perf_counter() - t0) * 1000.0
    assert res["grid_shape"][0] <= 40
    assert res["grid_shape"][1] <= 40
    assert res["status"] == "ok"
    assert len(res["corridors"]) >= 1
    # Critical #1: diagonal corridor must traverse the full study extent, NOT cut a corner!
    assert res["corridors"][0]["length_m"] > 1500.0
    assert elapsed_5_ms < 80.0
    json.dumps(res, allow_nan=False)

    # Diagonal 45 deg and 135 deg on 200m x 200m open site -> cross-site length >= 140m
    small_parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)
    for deg in (45.0, 135.0):
        diag_res = solve_wind_ventilation_corridor(
            [],
            parcel_boundary=small_parcel,
            prevailing_wind_dir_deg=deg,
            cell_size_m=50.0,
        )
        assert diag_res["status"] == "ok"
        assert len(diag_res["corridors"]) >= 1
        assert diag_res["corridors"][0]["length_m"] >= 140.0

    # Empty buildings on valid parcel -> smooth open site
    empty_res = solve_wind_ventilation_corridor([], parcel_boundary=small_parcel, prevailing_wind_dir_deg=180.0)
    assert empty_res["status"] == "ok"
    assert empty_res["mean_fai"] == 0.0
    assert empty_res["max_fai"] == 0.0
    assert empty_res["ventilation_tier"] == "smooth"


def test_wind_ventilation_out_of_parcel_buildings_qxt_tier_and_100bldg_perf() -> None:
    import time

    # Important #6a: far-away context buildings must NOT inflate parcel grid extent/resolution
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)
    inside_only = [{"id": "inside_1", "geometry": _rect_poly(20.0, 20.0, 45.0, 45.0), "height_m": 20.0}]
    buildings_with_far_context = [
        *inside_only,
        {"id": "far_away_1", "geometry": _rect_poly(5000.0, 5000.0, 5080.0, 5080.0), "height_m": 120.0},
    ]
    res_base = solve_wind_ventilation_corridor(
        inside_only,
        parcel_boundary=parcel,
        prevailing_wind_dir_deg=180.0,
        cell_size_m=50.0,
    )
    res_ctx = solve_wind_ventilation_corridor(
        buildings_with_far_context,
        parcel_boundary=parcel,
        prevailing_wind_dir_deg=180.0,
        cell_size_m=50.0,
    )
    assert res_ctx["cell_size_m"] == pytest.approx(50.0, abs=1.0)
    assert res_ctx["grid_shape"] == res_base["grid_shape"]
    assert res_ctx["mean_fai"] == pytest.approx(res_base["mean_fai"], abs=1e-4)
    assert "far_away_1" not in res_ctx["wind_blocking_building_ids"]

    # Minor #9: QX/T 437-2018 consistency — ~0.47 uniform FAI (<= 0.50) must be "moderate" & "ok", NOT "blocked"
    # 144m x 144m parcel with 3x3 cells (~48x48 = 2304 m2 each). One 44m wide x 24.5m tall building per cell -> FAI ~0.47
    mod_parcel = _rect_poly(0.0, 0.0, 144.0, 144.0)
    mod_buildings = [
        {
            "id": f"m_{ix}_{iy}",
            "geometry": _rect_poly(
                ix * 48.0 + 2.0,
                iy * 48.0 + 14.0,
                ix * 48.0 + 46.0,
                iy * 48.0 + 34.0,
            ),
            "height_m": 25.8,
        }
        for ix in range(3)
        for iy in range(3)
    ]
    res_mod = solve_wind_ventilation_corridor(
        mod_buildings,
        parcel_boundary=mod_parcel,
        prevailing_wind_dir_deg=180.0,
        cell_size_m=50.0,
    )
    assert 0.45 < res_mod["mean_fai"] <= 0.50
    assert res_mod["max_fai"] <= 0.50
    assert res_mod["stagnation_cell_count"] == 0
    assert res_mod["ventilation_tier"] == "moderate"
    assert res_mod["status"] == "ok"
    assert res_mod["wind_blocking_building_ids"] == []

    # Important #6b: 40x40 grid with 100 buildings runs in < 80ms
    large_parcel = _rect_poly(0.0, 0.0, 2400.0, 2400.0)
    bldgs_100 = [
        {
            "id": f"b_{ix}_{iy}",
            "geometry": _rect_poly(
                80.0 + ix * 220.0,
                80.0 + iy * 220.0,
                125.0 + ix * 220.0,
                115.0 + iy * 220.0,
            ),
            "height_m": 24.0,
        }
        for ix in range(10)
        for iy in range(10)
    ]
    # Warm up CRS/transformer cache once, then take best of 3 runs (immune to transient OS/GC jitter)
    _ = solve_wind_ventilation_corridor(bldgs_100, parcel_boundary=large_parcel, prevailing_wind_dir_deg=135.0, cell_size_m=50.0)
    timings_ms: list[float] = []
    res_100 = None
    for _ in range(3):
        t0 = time.perf_counter()
        res_100 = solve_wind_ventilation_corridor(
            bldgs_100,
            parcel_boundary=large_parcel,
            prevailing_wind_dir_deg=135.0,
            cell_size_m=50.0,
        )
        timings_ms.append((time.perf_counter() - t0) * 1000.0)
    assert res_100 is not None
    assert res_100["grid_shape"] == [40, 40]
    assert res_100["corridors"][0]["length_m"] > 1500.0
    assert min(timings_ms) < 80.0


def test_hydrology_non_covering_dem_nan_hole_and_downsample_nan_preservation() -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)

    # Critical #2a: non-overlapping dem_grid bounds -> insufficient_data (NEVER outside-parcel fallback!)
    far_bounds = [*_xy_to_lonlat(1000.0, 1000.0), *_xy_to_lonlat(1500.0, 1500.0)]
    res_far = solve_spatial_sponge_hydrology(
        parcel,
        dem_grid={"z": _make_sloped_dem(10, 10), "origin": "north_up", "bounds": far_bounds},
    )
    assert res_far["status"] == "insufficient_data"
    assert res_far["reason_code"] == "MISSING_DEM_OR_SUBCATCHMENTS"

    # Critical #2b: dem_grid covering wider area whose parcel interior is all NaN -> insufficient_data
    wider_bounds = [*_xy_to_lonlat(-200.0, -200.0), *_xy_to_lonlat(400.0, 400.0)]
    hole_z = [[15.0 for _ in range(12)] for _ in range(12)]
    for r in range(3, 9):
        for c in range(3, 9):
            hole_z[r][c] = float("nan")
    res_hole = solve_spatial_sponge_hydrology(
        parcel,
        dem_grid={"z": hole_z, "origin": "north_up", "bounds": wider_bounds},
    )
    assert res_hole["status"] == "insufficient_data"
    assert res_hole["reason_code"] == "MISSING_DEM_OR_SUBCATCHMENTS"

    # Critical #2c: oversized > 96x96 DEM with all-NaN parcel interior must preserve NaN after zoom -> insufficient_data
    big_hole_z = [[15.0 for _ in range(120)] for _ in range(120)]
    for r in range(35, 85):
        for c in range(35, 85):
            big_hole_z[r][c] = float("nan")
    res_big_hole = solve_spatial_sponge_hydrology(
        parcel,
        dem_grid={"z": big_hole_z, "origin": "north_up", "bounds": wider_bounds},
    )
    assert res_big_hole["status"] == "insufficient_data"
    assert res_big_hole["reason_code"] == "MISSING_DEM_OR_SUBCATCHMENTS"

    # Minor #12: dem_grid.bounds with bool must raise ValueError
    with pytest.raises(ValueError):
        solve_spatial_sponge_hydrology(
            parcel,
            dem_grid={"z": _make_sloped_dem(6, 6), "bounds": [False, 0.0, True, 1.0]},
        )


def test_hydrology_dem_path_security_and_invalid_geotiff(tmp_path: Path) -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)

    # Critical #3a: path traversal `..` raises ValueError
    with pytest.raises(ValueError, match="DEM_PATH_TRAVERSAL"):
        solve_spatial_sponge_hydrology(parcel, dem_path=str(tmp_path / ".." / "secret.tif"))

    # Critical #3b: NUL byte raises ValueError
    with pytest.raises(ValueError, match="INVALID_DEM_PATH"):
        solve_spatial_sponge_hydrology(parcel, dem_path="bad\x00dem.tif")

    # Critical #3c: disallowed allowed_root raises ValueError
    allowed_dir = tmp_path / "allowed"
    outside_dir = tmp_path / "outside"
    allowed_dir.mkdir()
    outside_dir.mkdir()
    outside_file = outside_dir / "outside.tif"
    outside_file.write_bytes(b"not a real tif")
    with pytest.raises(ValueError, match="DEM_PATH_TRAVERSAL"):
        solve_spatial_sponge_hydrology(parcel, dem_path=outside_file, allowed_root=allowed_dir)

    # Critical #3d: corrupt file inside allowed_root raises clean ValueError (not raw PIL/OSError)
    corrupt_file = allowed_dir / "corrupt.tif"
    corrupt_file.write_bytes(b"corrupt tiff bytes")
    with pytest.raises(ValueError):
        solve_spatial_sponge_hydrology(parcel, dem_path=corrupt_file, allowed_root=allowed_dir)


def test_hydrology_coincident_elevation_points_feature_subcatchments_flat_sink_and_large_site() -> None:
    parcel = _rect_poly(0.0, 0.0, 200.0, 200.0)

    # Important #4a: 3 coincident elevation points -> deduplicated (< 3 unique) -> insufficient_data (no QhullError!)
    coinc_pts = [
        {"geometry": _point_geom(100.0, 100.0), "z_m": 12.0},
        {"geometry": _point_geom(100.0, 100.0), "z_m": 12.4},
        {"geometry": _point_geom(100.0, 100.0), "z_m": 12.8},
    ]
    res_coinc = solve_spatial_sponge_hydrology(parcel, elevation_points=coinc_pts)
    assert res_coinc["status"] == "insufficient_data"
    assert res_coinc["reason_code"] == "MISSING_DEM_OR_SUBCATCHMENTS"

    # Important #4b: 3 distinct collinear points -> QhullError caught cleanly, falls back to nearest without crash
    collinear_pts = [
        {"geometry": _point_geom(20.0, 100.0), "z_m": 10.0},
        {"geometry": _point_geom(100.0, 100.0), "z_m": 12.0},
        {"geometry": _point_geom(180.0, 100.0), "z_m": 14.0},
    ]
    res_collinear = solve_spatial_sponge_hydrology(
        parcel,
        elevation_points=collinear_pts,
        lid_ratios={"bioretention_pct": 20.0, "permeable_paving_pct": 30.0, "green_roof_pct": 20.0},
    )
    assert res_collinear["engine_backend"] == "pyswmm_multi_subcatchment"

    # Important #5a: GeoJSON Feature subcatchments with properties (slope_pct, imperv_pct, id)
    feature_subs = [
        {
            "type": "Feature",
            "geometry": _rect_poly(0.0, 0.0, 100.0, 200.0),
            "properties": {"id": "feat_west", "slope_pct": 2.2, "imperv_pct": 60.0},
        },
        {
            "type": "Feature",
            "geometry": _rect_poly(100.0, 0.0, 200.0, 200.0),
            "properties": {"id": "feat_east", "slope_pct": 1.4, "imperv_pct": 50.0},
        },
    ]
    res_feat = solve_spatial_sponge_hydrology(
        parcel,
        subcatchments=feature_subs,
        lid_ratios={"bioretention_pct": 20.0, "permeable_paving_pct": 30.0, "green_roof_pct": 20.0},
    )
    assert res_feat["engine_backend"] == "pyswmm_multi_subcatchment"
    assert {s["id"] for s in res_feat["subcatchments"]} == {"feat_west", "feat_east"}
    sub_by_id = {s["id"]: s for s in res_feat["subcatchments"]}
    assert sub_by_id["feat_west"]["slope_pct"] == pytest.approx(2.2, abs=0.01)
    assert sub_by_id["feat_west"]["raw_imperv_pct"] == pytest.approx(60.0, abs=0.01)

    # Important #5b: > 16 explicit subcatchments raises clear ValueError("TOO_MANY_SUBCATCHMENTS")
    too_many = [
        {"id": f"s_{i}", "geometry": _rect_poly(i * 10.0, 0.0, (i + 1) * 10.0, 200.0), "slope_pct": 1.5}
        for i in range(17)
    ]
    with pytest.raises(ValueError, match="TOO_MANY_SUBCATCHMENTS"):
        solve_spatial_sponge_hydrology(parcel, subcatchments=too_many)

    # Minor #11: malformed building dict raises ValueError("INVALID_GEOMETRY")
    with pytest.raises(ValueError, match="INVALID_GEOMETRY"):
        solve_spatial_sponge_hydrology(
            parcel,
            buildings=[{"not_a_geom": 123}],
            dem_grid={"z": _make_sloped_dem(10, 10), "origin": "north_up"},
        )

    # Minor #13: wide flat-bottomed sink center cell (flow_acc == 1.0) must NOT punch a hole in hotspot polygon
    flat_basin = [[15.0 for _ in range(12)] for _ in range(12)]
    for r in range(3, 9):
        for c in range(3, 9):
            flat_basin[r][c] = 13.0
    res_flat = solve_spatial_sponge_hydrology(
        parcel,
        dem_grid={"z": flat_basin, "origin": "north_up"},
    )
    assert len(res_flat["inundation_hotspots"]) == 1
    hs_geom = res_flat["inundation_hotspots"][0]["geometry"]
    # Solid 6x6 depression must have NO interior hole ring
    assert hs_geom["type"] == "Polygon"
    assert len(hs_geom["coordinates"]) == 1

    # Minor #8: large 50 ha site (707m x 707m) scales SWMM5 conduit diameter without choking
    big_parcel = _rect_poly(0.0, 0.0, 707.0, 707.0)
    res_50ha = solve_spatial_sponge_hydrology(
        big_parcel,
        buildings=[{"id": "mega_b", "geometry": _rect_poly(100.0, 100.0, 500.0, 500.0)}],
        dem_grid={"z": _make_sloped_dem(16, 16), "origin": "north_up"},
        lid_ratios={"bioretention_pct": 25.0, "permeable_paving_pct": 35.0, "green_roof_pct": 30.0},
    )
    assert res_50ha["engine_backend"] == "pyswmm_multi_subcatchment"
    assert res_50ha["post_dev_peak_discharge_m3_s"] > res_50ha["lid_mitigated_peak_discharge_m3_s"] > 0.0


def test_municipal_empty_facilities_default_and_unknown_waste_scale() -> None:
    # Important #7: facilities=[] and receptors=[] / None must leave nimby_siting="not_evaluated"
    res_empty_list = solve_municipal_capacity_and_nimby(
        {"residential": 50_000.0},
        climate_zone="IV",
        available_capacities={"water_m3_day": 1_000.0, "sewage_m3_day": 900.0, "electric_kw": 5_000.0},
        facilities=[],
        receptors=[],
    )
    assert res_empty_list["nimby_siting"]["status"] == "not_evaluated"
    assert res_empty_list["status"] == "ok"
    assert res_empty_list["reason_code"] == "OK"

    res_empty_fac_none_rec = solve_municipal_capacity_and_nimby(
        {"residential": 50_000.0},
        climate_zone="IV",
        available_capacities={"water_m3_day": 1_000.0, "sewage_m3_day": 900.0, "electric_kw": 5_000.0},
        facilities=[],
        receptors=None,
    )
    assert res_empty_fac_none_rec["nimby_siting"]["status"] == "not_evaluated"
    assert res_empty_fac_none_rec["status"] == "ok"

    # Minor #10: unknown waste_transfer_station scale raises ValueError instead of relaxing to 15m
    receptors = [{"id": "res_1", "kind": "residential", "geometry": _rect_poly(0.0, 0.0, 20.0, 20.0)}]
    with pytest.raises(ValueError):
        check_municipal_nimby_siting(
            [{"id": "wts_bad", "kind": "waste_transfer_station", "scale": "super_jumbo", "geometry": _rect_poly(40.0, 0.0, 50.0, 10.0)}],
            receptors,
        )


def test_municipal_all_nimby_kinds_overlap_and_zero_supply_json_safety() -> None:
    import json

    # Zero upstream supply -> blocked & strictly JSON serializable (no Inf/NaN)
    zero_cap = audit_municipal_capacity(
        {"residential": 10_000.0},
        climate_zone="I",
        available_capacities={"water_m3_day": 0.0, "sewage_m3_day": 0.0, "electric_kw": 0.0, "heating_mw": 0.0},
    )
    assert zero_cap["status"] == "blocked"
    assert zero_cap["reason_code"] == "UTILITY_CAPACITY_EXCEEDED"
    assert zero_cap["capacity_balance"]["water"]["utilization_pct"] is None
    json.dumps(zero_cap, allow_nan=False)

    # Missing program GFA -> insufficient_data
    empty_gfa = audit_municipal_capacity({})
    assert empty_gfa["status"] == "insufficient_data"
    assert empty_gfa["reason_code"] == "MISSING_PROGRAM_GFA"

    # All NIMBY buffer rules: 110kV (15m), 220kV (30m), medium waste (30m), sewage pump (20m), plus overlapping receptor (0m)
    receptors = [
        {"id": "sch_1", "kind": "school", "geometry": _rect_poly(0.0, 0.0, 40.0, 30.0)},
        {"id": "hosp_1", "kind": "hospital", "geometry": _rect_poly(200.0, 0.0, 240.0, 30.0)},
    ]
    facilities = [
        {"id": "sub110", "kind": "substation_110kv", "geometry": _rect_poly(50.0, 0.0, 60.0, 10.0)},  # 10m < 15m
        {"id": "sub220", "kind": "substation_220kv", "geometry": _rect_poly(175.0, 0.0, 185.0, 10.0)},  # 15m < 30m from hosp_1
        {"id": "wts_med", "kind": "waste_transfer_station", "scale": "medium", "geometry": _rect_poly(175.0, 15.0, 185.0, 25.0)},  # 15m < 30m
        {"id": "pump_ov", "kind": "sewage_pump_station", "geometry": _rect_poly(10.0, 10.0, 20.0, 20.0)},  # 0m overlap with sch_1
    ]
    res = check_municipal_nimby_siting(facilities, receptors)
    assert res["status"] == "blocked"
    assert res["reason_code"] == "NIMBY_BUFFER_VIOLATION"
    viol_fac_ids = {v["facility_id"] for v in res["violations"]}
    assert {"sub110", "sub220", "wts_med", "pump_ov"}.issubset(viol_fac_ids)
    assert len(res["overlay_geojson"]["features"]) >= 4
    json.dumps(res, allow_nan=False)

    # C3 missing receptors when NIMBY facilities exist
    no_rec = check_municipal_nimby_siting(facilities, receptors=None)
    assert no_rec["status"] == "insufficient_data"
    assert no_rec["reason_code"] == "MISSING_SENSITIVE_RECEPTORS"

