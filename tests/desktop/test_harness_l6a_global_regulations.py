"""Offline TDD engineering tests for L6-A Global 12-Jurisdiction YAML Packs & 9 Zoning Operators (OP1-OP9).

Covers:
  - All 12 canonical global YAML packs under `desktop/backend/harness_planning/local_packs/*.yaml`
    schema validation, parameter fidelity, and deep-merged custom overrides.
  - `recommend_global_pack` accuracy across all 12 representative cities, China 6-digit adcodes,
    and ISO country codes.
  - `LocalRegulationProfileStore` isolated persistence strictly inside `<project_dir>/harness-proposals.duckdb`.
  - Positive (`ok`), violation (`blocked`), and honest missing-input (`insufficient_data`) tests
    for every single universal dynamic geometric operator OP1-OP9 across Tokyo, Shanghai,
    Guangzhou, Changchun, Chongqing, Singapore, Berlin, London, NYC, Dubai, and Sydney.
"""
from __future__ import annotations

from pathlib import Path
import time

import pytest
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon, box

from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_planning.local_regulations import (
    EXPECTED_GLOBAL_PACK_IDS,
    OPERATOR_IDS,
    LocalRegulationProfileStore,
    _iter_polygons,
    evaluate_global_regulations,
    list_global_regulation_packs,
    load_global_regulation_pack,
    recommend_global_pack,
)
from desktop.backend.harness_r0 import spatial
from desktop.backend.harness_sp2.rules_engine import LEGAL_DISCLAIMER

# Representative global city anchors (lon, lat)
CHANGCHUN = (125.32, 43.88)
BEIJING = (116.40, 39.90)
SHANGHAI = (121.47, 31.23)
GUANGZHOU = (113.26, 23.13)
CHONGQING = (106.55, 29.56)
TOKYO = (139.69, 35.69)
SINGAPORE = (103.82, 1.35)
BERLIN = (13.40, 52.52)
LONDON = (-0.13, 51.51)
NEW_YORK = (-74.01, 40.71)
DUBAI = (55.27, 25.20)
SYDNEY = (151.21, -33.87)


def _rect_wgs84(anchor: tuple[float, float], x0: float, y0: float, x1: float, y1: float) -> dict:
    lon0, lat0 = anchor
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin = plane.project(Point(lon0, lat0))
    return plane.output(box(origin.x + x0, origin.y + y0, origin.x + x1, origin.y + y1))


def _line_wgs84(anchor: tuple[float, float], coords: list[tuple[float, float]]) -> dict:
    lon0, lat0 = anchor
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin = plane.project(Point(lon0, lat0))
    line = LineString([(origin.x + x, origin.y + y) for x, y in coords])
    return plane.output(line)


def _poly_wgs84(anchor: tuple[float, float], coords: list[tuple[float, float]]) -> dict:
    lon0, lat0 = anchor
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin = plane.project(Point(lon0, lat0))
    poly = Polygon([(origin.x + x, origin.y + y) for x, y in coords])
    return plane.output(poly)


def _op_by_id(res: dict, op_id: str) -> dict:
    ops = {row["operator_id"]: row for row in res["operator_results"]}
    assert tuple(row["operator_id"] for row in res["operator_results"]) == OPERATOR_IDS
    return ops[op_id]


# ── 1. 12 Global Built-In YAML Packs & Schema Validation ──


def test_all_12_global_packs_load_with_exact_parameters():
    assert len(EXPECTED_GLOBAL_PACK_IDS) == 12
    packs = list_global_regulation_packs()
    assert len(packs) == 12
    loaded_ids = {p["pack_id"] for p in packs}
    assert loaded_ids == EXPECTED_GLOBAL_PACK_IDS

    by_id = {p["pack_id"]: p for p in packs}
    for pid, p in by_id.items():
        assert p["title_zh"]
        assert p["title_en"]
        assert p["jurisdiction_family"] in {"CN", "JP", "SG", "EU", "UK", "US", "MENA", "SH"}
        assert p["hemisphere_default"] in {"northern", "southern", "equatorial"}
        assert isinstance(p["representative_cities"], list) and len(p["representative_cities"]) >= 2
        assert isinstance(p["source_standards"], list) and len(p["source_standards"]) >= 1
        assert "solar" in p and "parameters" in p

    # Spot-check statutory parameter matrix across key jurisdictions
    ne = by_id["cn_northeast_severe_cold"]
    assert ne["solar"]["standard_day"] == "dahan"
    assert ne["solar"]["required_hours"] == pytest.approx(2.0)
    assert ne["solar"]["old_city_renewal_min_hours"] == pytest.approx(1.0)
    assert ne["parameters"]["setback_road_k_h"] == pytest.approx(0.20)
    assert ne["parameters"]["max_continuous_facade_width_m"] == pytest.approx(65.0)
    assert ne["parameters"]["min_baf_score"] == pytest.approx(0.35)

    east = by_id["cn_east_yangtze"]
    assert east["parameters"]["setback_water_blueline_m"] == pytest.approx(8.0)
    assert east["parameters"]["slant_road_slope"] == pytest.approx(1.2)
    assert east["parameters"]["min_permeability_pct"] == pytest.approx(15.0)

    south = by_id["cn_south_subtropical"]
    assert south["solar"]["standard_day"] == "dongzhi"
    assert south["solar"]["required_hours"] == pytest.approx(1.0)
    assert south["solar"]["special_sensitive_hours"] == pytest.approx(3.0)
    assert south["parameters"]["min_permeability_pct"] == pytest.approx(20.0)
    assert south["parameters"]["max_west_exposure_hours"] == pytest.approx(3.5)

    sw = by_id["cn_southwest_mountain"]
    assert sw["parameters"]["slope_setback_min_m"] == pytest.approx(4.0)
    assert sw["parameters"]["slope_setback_height_ratio"] == pytest.approx(0.40)

    jp = by_id["jp_bsa_slant_shadow"]
    assert jp["parameters"]["slant_road_slope"] == pytest.approx(1.5)
    assert jp["parameters"]["slant_lot_base_h_m"] == pytest.approx(20.0)
    assert jp["parameters"]["slant_poleward_base_h_m"] == pytest.approx(10.0)
    assert jp["parameters"]["road_width_far_coeff"] == pytest.approx(0.6)
    assert jp["parameters"]["shadow_isochrone_5m_max_h"] == pytest.approx(4.0)
    assert jp["parameters"]["shadow_isochrone_10m_max_h"] == pytest.approx(2.5)
    assert jp["parameters"]["max_pops_bonus_far_pct"] == pytest.approx(15.0)

    sg = by_id["sg_tropical_ura"]
    assert sg["hemisphere_default"] == "equatorial"
    assert sg["parameters"]["min_permeability_pct"] == pytest.approx(25.0)
    assert sg["parameters"]["min_baf_score"] == pytest.approx(0.45)
    assert sg["parameters"]["max_west_exposure_hours"] == pytest.approx(3.0)

    eu = by_id["eu_continental_baunvo"]
    assert eu["parameters"]["sep_alpha_h"] == pytest.approx(0.40)
    assert eu["parameters"]["sep_d0_m"] == pytest.approx(3.0)
    assert eu["parameters"]["btz_min_frontage_pct"] == pytest.approx(65.0)
    assert eu["parameters"]["min_baf_score"] == pytest.approx(0.40)

    uk = by_id["uk_bre_daylight"]
    assert uk["parameters"]["slant_road_slope"] == pytest.approx(0.466)
    assert uk["parameters"]["slant_lot_slope"] == pytest.approx(1.0)
    assert uk["parameters"]["sep_alpha_h"] == pytest.approx(0.25)

    us = by_id["us_sky_exposure_fbc"]
    assert us["parameters"]["slant_road_base_h_m"] == pytest.approx(26.0)
    assert us["parameters"]["slant_road_slope"] == pytest.approx(2.7)
    assert us["parameters"]["max_tower_coverage_pct"] == pytest.approx(40.0)
    assert us["parameters"]["min_tower_stepback_m"] == pytest.approx(4.5)
    assert us["parameters"]["max_pops_bonus_far_pct"] == pytest.approx(20.0)

    mena = by_id["mena_arid_courtyard"]
    assert mena["parameters"]["target_canyon_hw_min"] == pytest.approx(1.2)
    assert mena["parameters"]["target_canyon_hw_max"] == pytest.approx(2.5)
    assert mena["parameters"]["max_west_exposure_hours"] == pytest.approx(2.5)
    assert mena["parameters"]["min_arcade_continuity_pct"] == pytest.approx(60.0)

    sh = by_id["sh_aus_latam_solar"]
    assert sh["hemisphere_default"] == "southern"
    assert sh["solar"]["standard_day"] == "winter_solstice_south"
    assert sh["solar"]["special_sensitive_day"] == "winter_solstice_south"
    assert sh["parameters"]["slant_poleward_base_h_m"] == pytest.approx(10.0)
    assert sh["parameters"]["sep_privacy_tiers_m"] == [[4, 12.0], [8, 18.0], [99, 24.0]]

    with pytest.raises(ValueError):
        load_global_regulation_pack("nonexistent_pack")


def test_recommend_global_pack_all_12_cities_and_adcodes():
    cases = [
        (CHANGCHUN, "cn_northeast_severe_cold"),
        (BEIJING, "cn_north_cold"),
        (SHANGHAI, "cn_east_yangtze"),
        (GUANGZHOU, "cn_south_subtropical"),
        (CHONGQING, "cn_southwest_mountain"),
        (TOKYO, "jp_bsa_slant_shadow"),
        (SINGAPORE, "sg_tropical_ura"),
        (BERLIN, "eu_continental_baunvo"),
        (LONDON, "uk_bre_daylight"),
        (NEW_YORK, "us_sky_exposure_fbc"),
        (DUBAI, "mena_arid_courtyard"),
        (SYDNEY, "sh_aus_latam_solar"),
        # Additional global checks
        ((-46.63, -23.55), "sh_aus_latam_solar"),  # São Paulo
        ((135.50, 34.69), "jp_bsa_slant_shadow"),  # Osaka
        ((114.17, 22.32), "cn_south_subtropical"),  # Hong Kong
        ((104.07, 30.67), "cn_southwest_mountain"),  # Chengdu
        ((108.94, 34.34), "cn_north_cold"),  # Xi'an
        ((2.35, 48.86), "eu_continental_baunvo"),  # Paris
    ]
    for (lon, lat), expected_id in cases:
        rec = recommend_global_pack(lon, lat)
        assert rec["pack_id"] == expected_id, f"({lon}, {lat}) expected {expected_id}, got {rec['pack_id']}"

    # Explicit China GB/T 2260 province_code mapping
    assert recommend_global_pack(116.4, 39.9, province_code="220000")["pack_id"] == "cn_northeast_severe_cold"
    assert recommend_global_pack(121.4, 31.2, province_code="110000")["pack_id"] == "cn_north_cold"
    assert recommend_global_pack(116.4, 39.9, province_code="310000")["pack_id"] == "cn_east_yangtze"
    assert recommend_global_pack(116.4, 39.9, province_code="440000")["pack_id"] == "cn_south_subtropical"
    assert recommend_global_pack(116.4, 39.9, province_code="500000")["pack_id"] == "cn_southwest_mountain"
    assert recommend_global_pack(0.0, 0.0, country_code="JP")["pack_id"] == "jp_bsa_slant_shadow"


def test_local_regulation_profile_store_roundtrip_and_overrides(tmp_path: Path):
    folder = tmp_path / "l6a_reg_site"
    folder.mkdir(parents=True)
    store = LocalRegulationProfileStore(folder, "l6a_reg_site")

    assert store.get_profile() is None
    # Reading non-existent profile must not create workspace.duckdb
    assert not (folder / "workspace.duckdb").exists()

    saved = store.save_profile(
        pack_id="cn_east_yangtze",
        custom_overrides={
            "parameters": {
                "max_continuous_facade_width_m": 50.0,
                "setback_water_blueline_m": 12.0,
            },
            "solar": {"min_open_space_sun_pct": 55.0},
        },
    )
    assert saved["pack_id"] == "cn_east_yangtze"
    assert saved["effective_pack"]["parameters"]["max_continuous_facade_width_m"] == pytest.approx(50.0)
    assert saved["effective_pack"]["parameters"]["setback_water_blueline_m"] == pytest.approx(12.0)
    assert saved["effective_pack"]["solar"]["min_open_space_sun_pct"] == pytest.approx(55.0)
    # Persisted strictly in harness-proposals.duckdb
    assert (folder / "harness-proposals.duckdb").exists()
    assert not (folder / "workspace.duckdb").exists()

    loaded = store.get_profile()
    assert loaded is not None
    assert loaded["pack_id"] == "cn_east_yangtze"
    assert loaded["effective_pack"]["parameters"]["max_continuous_facade_width_m"] == pytest.approx(50.0)

    # Update profile to another jurisdiction cleanly without duplicate PK errors
    updated = store.save_profile(
        pack_id="jp_bsa_slant_shadow",
        custom_overrides={"road_width_far_coeff": 0.4},
    )
    assert updated["pack_id"] == "jp_bsa_slant_shadow"
    assert updated["effective_pack"]["parameters"]["road_width_far_coeff"] == pytest.approx(0.4)
    assert store.get_profile()["pack_id"] == "jp_bsa_slant_shadow"

    # Flat override also works cleanly, unknown override key raises ValueError
    merged_flat = load_global_regulation_pack("eu_continental_baunvo", overrides={"sep_alpha_h": 0.50})
    assert merged_flat["parameters"]["sep_alpha_h"] == pytest.approx(0.50)
    with pytest.raises(ValueError):
        load_global_regulation_pack("eu_continental_baunvo", overrides={"unknown_param_xyz": 99.0})


# ── 2. OP1: Piecewise Setback (Road / Water Blueline / Lot / Locked Clamp) ──


def test_op1_piecewise_setback_shanghai_road_water_and_locked_clamp():
    parcel = _rect_wgs84(SHANGHAI, 0, 0, 100, 100)
    road_south = _line_wgs84(SHANGHAI, [(-10, -2), (110, -2)])
    water_east = _line_wgs84(SHANGHAI, [(102, -5), (102, 105)])

    # Compliant: 30m tower -> road req = 5 + 0.15*(30-24) = 5.9m; water req = 8.0m; lot req = 4 + 0.12*6 = 4.72m
    ok_res = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=parcel,
        buildings=[{"id": "b1", "geometry": _rect_wgs84(SHANGHAI, 12, 10, 88, 88), "height_m": 30.0}],
        roads=[road_south],
        water_geoms=[water_east],
        front_road_width_m=24.0,
    )
    assert ok_res["disclaimer"] == LEGAL_DISCLAIMER
    assert ok_res["locked_conditions_meta"]["locked_active"] is False
    op1_ok = _op_by_id(ok_res, "OP1_PIECEWISE_SETBACK")
    assert op1_ok["status"] == "ok"

    # Violates water blueline (only 4m from east edge < 8.0m)
    blk_water = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=parcel,
        buildings=[{"id": "b1", "geometry": _rect_wgs84(SHANGHAI, 12, 10, 96, 88), "height_m": 30.0}],
        roads=[road_south],
        water_geoms=[water_east],
        front_road_width_m=24.0,
    )
    op1_w = _op_by_id(blk_water, "OP1_PIECEWISE_SETBACK")
    assert op1_w["status"] == "blocked"
    assert any(v["edge_class"] == "water_blueline" for v in op1_w["violations"])

    # Human-locked min_setback_m=15.0 hard-clamps road setback above pack's 5.9m -> blocks 10m setback
    locked_res = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=parcel,
        buildings=[{"id": "b1", "geometry": _rect_wgs84(SHANGHAI, 20, 10, 80, 80), "height_m": 30.0}],
        roads=[road_south],
        front_road_width_m=24.0,
        locked_conditions={"min_setback_m": 15.0},
    )
    op1_l = _op_by_id(locked_res, "OP1_PIECEWISE_SETBACK")
    assert op1_l["status"] == "blocked"
    assert locked_res["locked_conditions_meta"]["locked_active"] is True
    assert "min_setback_m" in locked_res["locked_conditions_meta"]["clamped_fields"]

    # Missing parcel_boundary -> insufficient_data
    miss_res = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=None,
        buildings=[{"id": "b1", "geometry": _rect_wgs84(SHANGHAI, 12, 10, 50, 50), "height_m": 30.0}],
    )
    assert _op_by_id(miss_res, "OP1_PIECEWISE_SETBACK")["status"] == "insufficient_data"


# ── 3. OP2: 3D Slant / Sky Exposure Planes (Tokyo, NYC, Sydney SH South-Edge, Missing Data) ──


def test_op2_slant_planes_tokyo_nyc_sydney_and_missing_road():
    # Tokyo: road (0+1.5*d), lot (20+1.25*d), poleward North (10+1.25*d)
    jp_parcel = _rect_wgs84(TOKYO, 0, 0, 80, 80)
    jp_road = _line_wgs84(TOKYO, [(-5, -2), (85, -2)])
    # Center low building (18m, 30m from north/south/east/west -> poleward allows 10+1.25*30=47.5m)
    jp_ok = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "t1", "geometry": _rect_wgs84(TOKYO, 25, 25, 55, 55), "height_m": 18.0}],
        roads=[jp_road],
        front_road_width_m=12.0,
    )
    assert _op_by_id(jp_ok, "OP2_SLANT_SKY_EXPOSURE_PLANE")["status"] == "ok"

    # Tall building 4m from north boundary -> poleward allows 10 + 1.25*4 = 15.0m; H=40m -> breach=25m!
    jp_blk = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "t_tall", "geometry": _rect_wgs84(TOKYO, 25, 45, 55, 76), "height_m": 40.0}],
        roads=[jp_road],
        front_road_width_m=12.0,
    )
    op2_jp = _op_by_id(jp_blk, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    assert op2_jp["status"] == "blocked"
    assert op2_jp["metrics"]["max_breach_m"] > 20.0
    breach_feats = [
        f for f in jp_blk["overlay_geojson"]["features"]
        if f["properties"].get("layer") == "slant_plane_breach"
    ]
    assert len(breach_feats) >= 1

    # NYC Sky Exposure Plane: road slant 26 + 2.7*(d + W_road)
    nyc_parcel = _rect_wgs84(NEW_YORK, 0, 0, 80, 80)
    nyc_road = _line_wgs84(NEW_YORK, [(-5, -2), (85, -2)])
    # At d=2m, W=12m -> allowed = 26 + 2.7*(14) = 63.8m; building H=85m -> blocked!
    nyc_blk = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=nyc_parcel,
        buildings=[{"id": "ny1", "geometry": _rect_wgs84(NEW_YORK, 20, 2, 60, 40), "height_m": 85.0}],
        roads=[nyc_road],
        front_road_width_m=12.0,
    )
    assert _op_by_id(nyc_blk, "OP2_SLANT_SKY_EXPOSURE_PLANE")["status"] == "blocked"

    # Sydney Southern Hemisphere (lat < 0): poleward slant plane (10 + 1.0*d) applies to SOUTH boundary!
    syd_parcel = _rect_wgs84(SYDNEY, 0, 0, 80, 80)
    syd_road_north = _line_wgs84(SYDNEY, [(-5, 82), (85, 82)])
    # Building 5m from SOUTH edge (y=5..25) with H=30m -> allowed = 10 + 1.0*5 = 15m -> blocked!
    syd_blk = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=syd_parcel,
        buildings=[{"id": "syd1", "geometry": _rect_wgs84(SYDNEY, 20, 5, 60, 25), "height_m": 30.0}],
        roads=[syd_road_north],
        front_road_width_m=20.0,
    )
    op2_syd = _op_by_id(syd_blk, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    assert op2_syd["status"] == "blocked"
    assert any(v["plane_type"] == "poleward" for v in op2_syd["violations"])

    # Same building placed 5m from NORTH road (y=55..75, 55m away from SOUTH poleward edge!) with W=20m:
    # road slant allows 12 + 1.0*(5+20)=37m >= 30m; south poleward allows 10 + 55 = 65m >= 30m -> ok!
    syd_ok = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=syd_parcel,
        buildings=[{"id": "syd_ok", "geometry": _rect_wgs84(SYDNEY, 20, 55, 60, 75), "height_m": 30.0}],
        roads=[syd_road_north],
        front_road_width_m=20.0,
    )
    assert _op_by_id(syd_ok, "OP2_SLANT_SKY_EXPOSURE_PLANE")["status"] == "ok"

    # Road-slant-only pack (cn_east_yangtze) without roads/front_road_width_m -> strictly insufficient_data!
    east_miss = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=_rect_wgs84(SHANGHAI, 0, 0, 80, 80),
        buildings=[{"id": "e1", "geometry": _rect_wgs84(SHANGHAI, 20, 20, 60, 60), "height_m": 20.0}],
    )
    assert _op_by_id(east_miss, "OP2_SLANT_SKY_EXPOSURE_PLANE")["status"] == "insufficient_data"


# ── 4. OP3: Proportional Separation & Abstandsflächen (Berlin 0.4H + Sydney SEPP 65) ──


def test_op3_separation_berlin_abstand_and_sydney_sepp65():
    # Berlin 0.4H Abstandsflächen to non-road lot lines even for a SINGLE building
    ber_parcel = _rect_wgs84(BERLIN, 0, 0, 80, 80)
    ber_road = _line_wgs84(BERLIN, [(-5, -2), (85, -2)])
    # H=30m -> 0.4*30 = 12.0m required to east/west/north lot lines; placed 6m from west lot -> blocked!
    ber_blk = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{"id": "ber1", "geometry": _rect_wgs84(BERLIN, 6, 15, 40, 45), "height_m": 30.0}],
        roads=[ber_road],
    )
    op3_ber = _op_by_id(ber_blk, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    assert op3_ber["status"] == "blocked"
    assert any(v["check_kind"] == "lot_line_abstand" for v in op3_ber["violations"])

    # Move building to 15m from all lot lines -> ok!
    ber_ok = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{"id": "ber1", "geometry": _rect_wgs84(BERLIN, 15, 15, 65, 65), "height_m": 30.0}],
        roads=[ber_road],
    )
    assert _op_by_id(ber_ok, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")["status"] == "ok"

    # Sydney SEPP 65 privacy tiers: 10 storeys (30m) primary-facing requires 24.0m
    syd_parcel = _rect_wgs84(SYDNEY, 0, 0, 120, 120)
    syd_blk = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=syd_parcel,
        buildings=[
            {"id": "a", "geometry": _rect_wgs84(SYDNEY, 20, 20, 80, 35), "height_m": 30.0, "floors": 10},
            {"id": "b", "geometry": _rect_wgs84(SYDNEY, 20, 51, 80, 66), "height_m": 30.0, "floors": 10},  # 16m gap < 24m
        ],
    )
    assert _op_by_id(syd_blk, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")["status"] == "blocked"

    syd_ok = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=syd_parcel,
        buildings=[
            {"id": "a", "geometry": _rect_wgs84(SYDNEY, 20, 20, 80, 35), "height_m": 30.0, "floors": 10},
            {"id": "b", "geometry": _rect_wgs84(SYDNEY, 20, 62, 80, 77), "height_m": 30.0, "floors": 10},  # 27m >= 24m
        ],
    )
    assert _op_by_id(syd_ok, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")["status"] == "ok"

    # Sydney SEPP 65 gable-to-gable (end-to-end East-West 10F slabs): half tier = 12.0m
    syd_gable_ok = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=_rect_wgs84(SYDNEY, 0, 0, 160, 80),
        buildings=[
            {"id": "g1", "geometry": _rect_wgs84(SYDNEY, 10, 20, 60, 35), "height_m": 30.0, "floors": 10},
            {"id": "g2", "geometry": _rect_wgs84(SYDNEY, 74, 20, 124, 35), "height_m": 30.0, "floors": 10},  # 14m >= 12m
        ],
    )
    assert _op_by_id(syd_gable_ok, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")["status"] == "ok"

    syd_gable_blk = evaluate_global_regulations(
        pack_id="sh_aus_latam_solar",
        parcel_boundary=_rect_wgs84(SYDNEY, 0, 0, 160, 80),
        buildings=[
            {"id": "g1", "geometry": _rect_wgs84(SYDNEY, 10, 20, 60, 35), "height_m": 30.0, "floors": 10},
            {"id": "g2", "geometry": _rect_wgs84(SYDNEY, 69, 20, 119, 35), "height_m": 30.0, "floors": 10},  # 9m < 12m
        ],
    )
    op3_gblk = _op_by_id(syd_gable_blk, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    assert op3_gblk["status"] == "blocked"
    assert op3_gblk["violations"][0]["facing_mode"] == "gable_to_gable"

    # No buildings -> insufficient_data
    empty_res = evaluate_global_regulations(pack_id="sh_aus_latam_solar", parcel_boundary=syd_parcel, buildings=[])
    assert _op_by_id(empty_res, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")["status"] == "insufficient_data"


# ── 5. OP4: Anti-Wall Continuous Facade Width & Permeability (Guangzhou SBD) ──


def test_op4_facade_width_merge_and_permeability_guangzhou():
    gz_parcel = _rect_wgs84(GUANGZHOU, 0, 0, 120, 80)
    gz_road = _line_wgs84(GUANGZHOU, [(-5, -2), (125, -2)])
    # Two 35m wide buildings with 4m gap (< 6m merge_gap) -> merges to 74m > 60m -> blocked!
    gz_merge_blk = evaluate_global_regulations(
        pack_id="cn_south_subtropical",
        parcel_boundary=gz_parcel,
        buildings=[
            {"id": "w1", "geometry": _rect_wgs84(GUANGZHOU, 10, 20, 45, 40), "height_m": 40.0},
            {"id": "w2", "geometry": _rect_wgs84(GUANGZHOU, 49, 20, 84, 40), "height_m": 40.0},
        ],
        roads=[gz_road],
    )
    op4_m = _op_by_id(gz_merge_blk, "OP4_FACADE_WIDTH_AND_PERMEABILITY")
    assert op4_m["status"] == "blocked"
    assert op4_m["metrics"]["max_merged_width_m"] == pytest.approx(74.0, abs=0.5)

    # Separate by 10m (>= 6m): max width = 35m <= 60m, total occupied = 70m / 120m -> permeability 41.7% >= 20% -> ok!
    gz_ok = evaluate_global_regulations(
        pack_id="cn_south_subtropical",
        parcel_boundary=gz_parcel,
        buildings=[
            {"id": "w1", "geometry": _rect_wgs84(GUANGZHOU, 10, 20, 45, 40), "height_m": 40.0},
            {"id": "w2", "geometry": _rect_wgs84(GUANGZHOU, 55, 20, 90, 40), "height_m": 40.0},
        ],
        roads=[gz_road],
    )
    op4_ok = _op_by_id(gz_ok, "OP4_FACADE_WIDTH_AND_PERMEABILITY")
    assert op4_ok["status"] == "ok"
    assert op4_ok["metrics"]["permeability_pct"] > 35.0

    # Two 52m wide blocks with 6.5m gap: max_width=52m <= 60m, but permeability=(120-104)/120=13.3% < 20% -> blocked!
    gz_perm_blk = evaluate_global_regulations(
        pack_id="cn_south_subtropical",
        parcel_boundary=gz_parcel,
        buildings=[
            {"id": "w1", "geometry": _rect_wgs84(GUANGZHOU, 4, 20, 56, 40), "height_m": 40.0},
            {"id": "w2", "geometry": _rect_wgs84(GUANGZHOU, 62.5, 20, 114.5, 40), "height_m": 40.0},
        ],
        roads=[gz_road],
    )
    assert _op_by_id(gz_perm_blk, "OP4_FACADE_WIDTH_AND_PERMEABILITY")["status"] == "blocked"


# ── 6. OP5: Form-Based Build-to-Zone (BTZ) Frontage (Berlin vs Changchun) ──


def test_op5_btz_frontage_berlin_and_missing_roads():
    ber_parcel = _rect_wgs84(BERLIN, 0, 0, 100, 80)
    ber_road = _line_wgs84(BERLIN, [(-5, -2), (105, -2)])
    # Berlin BTZ: [0.0, 6.0]m, 65%..95% frontage
    ber_ok = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{"id": "p1", "geometry": _rect_wgs84(BERLIN, 10, 3, 90, 25), "height_m": 20.0}],
        roads=[ber_road],
    )
    op5_ok = _op_by_id(ber_ok, "OP5_BUILD_TO_ZONE_FRONTAGE")
    assert op5_ok["status"] == "ok"
    assert op5_ok["metrics"]["frontage_ratio_pct"] == pytest.approx(80.0, abs=1.0)

    # Recessed 15m back (outside [0, 6]m) -> 0% frontage -> blocked!
    ber_blk = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{"id": "p1", "geometry": _rect_wgs84(BERLIN, 10, 15, 90, 35), "height_m": 20.0}],
        roads=[ber_road],
    )
    assert _op_by_id(ber_blk, "OP5_BUILD_TO_ZONE_FRONTAGE")["status"] == "blocked"

    # Missing roads when BTZ required -> insufficient_data
    ber_miss = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{"id": "p1", "geometry": _rect_wgs84(BERLIN, 10, 3, 90, 25), "height_m": 20.0}],
    )
    assert _op_by_id(ber_miss, "OP5_BUILD_TO_ZONE_FRONTAGE")["status"] == "insufficient_data"

    # Changchun has no BTZ rule -> ok + applicable=False
    ne_res = evaluate_global_regulations(
        pack_id="cn_northeast_severe_cold",
        parcel_boundary=_rect_wgs84(CHANGCHUN, 0, 0, 100, 80),
        buildings=[{"id": "c1", "geometry": _rect_wgs84(CHANGCHUN, 15, 15, 65, 35), "height_m": 30.0}],
    )
    op5_ne = _op_by_id(ne_res, "OP5_BUILD_TO_ZONE_FRONTAGE")
    assert op5_ne["status"] == "ok"
    assert op5_ne["applicable"] is False


# ── 7. OP6: Tower Coverage, Tower Stepback & Road-Width FAR (NYC + Tokyo) ──


def test_op6_tower_coverage_stepback_nyc_and_road_far_tokyo():
    # NYC: max_tower_coverage_pct=40%, min_tower_stepback_m=4.5m
    nyc_parcel = _rect_wgs84(NEW_YORK, 0, 0, 100, 100)
    nyc_road = _line_wgs84(NEW_YORK, [(-5, -2), (105, -2)])
    # Articulated podium (60x50 at y=4..54) + tower (50x40 at y=10..50 -> stepback=6m >= 4.5m, cov=20% <= 40%) -> ok
    nyc_ok = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=nyc_parcel,
        buildings=[{
            "id": "ny_ok",
            "geometry": _rect_wgs84(NEW_YORK, 20, 4, 80, 54),
            "podium_height_m": 15.0,
            "tower_geometry": _rect_wgs84(NEW_YORK, 25, 10, 75, 50),
            "height_m": 60.0,
        }],
        roads=[nyc_road],
        front_road_width_m=24.0,
    )
    assert _op_by_id(nyc_ok, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")["status"] == "ok"

    # Tower coverage 50% (> 40%) & stepback 1.0m (< 4.5m) -> blocked!
    nyc_blk = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=nyc_parcel,
        buildings=[{
            "id": "ny_blk",
            "geometry": _rect_wgs84(NEW_YORK, 10, 4, 90, 74),
            "podium_height_m": 15.0,
            "tower_geometry": _rect_wgs84(NEW_YORK, 10, 5, 90, 67.5),  # 80*62.5 = 5000m2 (50%), stepback=1m
            "height_m": 60.0,
        }],
        roads=[nyc_road],
        front_road_width_m=24.0,
    )
    op6_nyc = _op_by_id(nyc_blk, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")
    assert op6_nyc["status"] == "blocked"
    assert len(op6_nyc["violations"]) >= 2

    # Tokyo: road_width_far_coeff=0.6 -> missing front_road_width_m strictly returns insufficient_data!
    jp_parcel = _rect_wgs84(TOKYO, 0, 0, 50, 50)  # 2500 m2
    jp_bldg = [{"id": "j1", "geometry": _rect_wgs84(TOKYO, 10, 10, 40, 40), "height_m": 30.0, "floors": 10}]  # GFA=9000, FAR=3.6
    jp_miss = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=jp_bldg,
    )
    op6_miss = _op_by_id(jp_miss, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")
    assert op6_miss["status"] == "insufficient_data"
    assert "front_road_width_m" in op6_miss["missing_inputs"]

    # With narrow 5.0m front road: cap = 0.6 * 5.0 = 3.0 < actual FAR 3.6 -> blocked!
    jp_blk = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=jp_bldg,
        front_road_width_m=5.0,
    )
    assert _op_by_id(jp_blk, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")["status"] == "blocked"

    # With 8.0m front road: cap = 4.8 >= 3.6 -> ok!
    jp_ok = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=jp_bldg,
        front_road_width_m=8.0,
    )
    assert _op_by_id(jp_ok, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")["status"] == "ok"

    # With locked max_far=2.5 clamping Tokyo's 4.8 road-FAR cap -> actual FAR 3.6 > 2.5 -> blocked!
    jp_locked_blk = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=jp_bldg,
        front_road_width_m=8.0,
        locked_conditions={"max_far": 2.5},
    )
    assert _op_by_id(jp_locked_blk, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")["status"] == "blocked"
    assert "max_far" in jp_locked_blk["locked_conditions_meta"]["clamped_fields"]


# ── 8. OP7: Off-Lot Shadow Isochrone (Tokyo 5m/10m) & Open-Space Sun (Changchun) ──


def test_op7_shadow_isochrone_tokyo_and_open_space_sun_changchun():
    # Tokyo 5m/10m winter solstice shadow isochrone (caps 4.0h / 2.5h)
    jp_parcel = _rect_wgs84(TOKYO, 0, 0, 60, 60)
    # Huge 60m tall wide slab close to north boundary casts long winter shadow across 5m and 10m rings -> blocked!
    jp_blk = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "j_slab", "geometry": _rect_wgs84(TOKYO, 5, 35, 55, 55), "height_m": 60.0}],
    )
    op7_jp_blk = _op_by_id(jp_blk, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")
    assert op7_jp_blk["status"] == "blocked"
    assert op7_jp_blk["metrics"]["max_hours_5m"] > 4.0 or op7_jp_blk["metrics"]["max_hours_10m"] > 2.5
    iso_feats = [
        f for f in jp_blk["overlay_geojson"]["features"]
        if f["properties"].get("layer") == "shadow_isochrone"
    ]
    assert len(iso_feats) >= 1

    # Low 9m pavilion centered in parcel -> shadow doesn't exceed 5m/10m caps -> ok!
    jp_ok = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "j_low", "geometry": _rect_wgs84(TOKYO, 22, 18, 38, 30), "height_m": 9.0}],
    )
    assert _op_by_id(jp_ok, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")["status"] == "ok"

    # Changchun open-space sun coverage (>= 50% receiving >= 2.0h on dahan)
    cc_parcel = _rect_wgs84(CHANGCHUN, 0, 0, 80, 80)
    courtyard = _rect_wgs84(CHANGCHUN, 15, 25, 65, 55)
    # Tall 65m wide wall directly south of courtyard blocks >50% of courtyard -> blocked!
    cc_blk = evaluate_global_regulations(
        pack_id="cn_northeast_severe_cold",
        parcel_boundary=cc_parcel,
        buildings=[{"id": "wall", "geometry": _rect_wgs84(CHANGCHUN, 5, 5, 75, 20), "height_m": 65.0}],
        open_spaces=[courtyard],
    )
    op7_cc_blk = _op_by_id(cc_blk, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")
    assert op7_cc_blk["status"] == "blocked"
    assert op7_cc_blk["metrics"]["open_space_sun_pct"] < 50.0

    # Building placed NORTH of courtyard leaves courtyard completely sunlit -> ok!
    cc_ok = evaluate_global_regulations(
        pack_id="cn_northeast_severe_cold",
        parcel_boundary=cc_parcel,
        buildings=[{"id": "north_b", "geometry": _rect_wgs84(CHANGCHUN, 15, 60, 65, 75), "height_m": 30.0}],
        open_spaces=[courtyard],
    )
    op7_cc_ok = _op_by_id(cc_ok, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")
    assert op7_cc_ok["status"] == "ok"
    assert op7_cc_ok["metrics"]["open_space_sun_pct"] >= 90.0

    # Fallback when open_spaces=None uses (parcel - union(buildings)) cleanly
    cc_fallback = evaluate_global_regulations(
        pack_id="cn_northeast_severe_cold",
        parcel_boundary=cc_parcel,
        buildings=[{"id": "north_b", "geometry": _rect_wgs84(CHANGCHUN, 15, 60, 65, 75), "height_m": 30.0}],
    )
    op7_fb = _op_by_id(cc_fallback, "OP7_BOUNDARY_SHADOW_ISOCHRONE_AND_OPEN_SPACE_SUN")
    assert op7_fb["status"] == "ok"
    assert op7_fb["metrics"]["open_space_sample_count"] > 50


# ── 9. OP8: Ecological Biotope BAF/GnPR, GFA Exemption & POPS Bonus Lock ──


def test_op8_baf_missing_data_exemption_and_locked_pops_bonus():
    sg_parcel = _rect_wgs84(SINGAPORE, 0, 0, 100, 100)  # 10,000 m2
    sg_bldg = [{"id": "sg1", "geometry": _rect_wgs84(SINGAPORE, 20, 20, 70, 60), "height_m": 30.0, "floors": 10}]  # GFA=20,000

    # Absent surface_areas_m2 -> strictly insufficient_data (NEVER BAF=0!)
    miss = evaluate_global_regulations(
        pack_id="sg_tropical_ura",
        parcel_boundary=sg_parcel,
        buildings=sg_bldg,
    )
    op8_miss = _op_by_id(miss, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    assert op8_miss["status"] == "insufficient_data"
    assert op8_miss["metrics"]["baf_score"] is None
    assert "surface_areas_m2" in op8_miss["missing_inputs"]

    # Passing BAF (0.30*1.0 + 0.20*0.5 + 0.30*0.3 = 0.49 >= 0.45) & exempt GFA 8% <= 10% -> ok!
    ok = evaluate_global_regulations(
        pack_id="sg_tropical_ura",
        parcel_boundary=sg_parcel,
        buildings=sg_bldg,
        surface_areas_m2={
            "natural_soil_green": 3000.0,
            "green_roof": 2000.0,
            "vertical_greenery": 3000.0,
        },
        exempt_gfa_m2=1600.0,
    )
    op8_ok = _op_by_id(ok, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    assert op8_ok["status"] == "ok"
    assert op8_ok["metrics"]["baf_score"] == pytest.approx(0.49, abs=0.01)

    # Low BAF (0.15 < 0.45) + excessive exempt GFA (15% > 10%) -> blocked!
    blk = evaluate_global_regulations(
        pack_id="sg_tropical_ura",
        parcel_boundary=sg_parcel,
        buildings=sg_bldg,
        surface_areas_m2={"permeable_paving": 5000.0},
        exempt_gfa_m2=3000.0,
    )
    op8_blk = _op_by_id(blk, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    assert op8_blk["status"] == "blocked"
    assert len(op8_blk["violations"]) == 2

    # NYC POPS bonus (20%): actual_far = 4.4 on 10,000m2 parcel; locked max_far=4.0
    nyc_parcel = _rect_wgs84(NEW_YORK, 0, 0, 100, 100)
    nyc_bldg = [{"id": "n1", "geometry": _rect_wgs84(NEW_YORK, 20, 20, 60, 75), "height_m": 60.0, "floors": 20}]  # GFA=44,000, FAR=4.4
    # With allow_pops_bonus=True and 2000m2 POPS (20% bonus -> cap 4.8) -> ok!
    pops_ok = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=nyc_parcel,
        buildings=nyc_bldg,
        surface_areas_m2={"natural_soil_green": 3500.0},
        pops_area_m2=2000.0,
        locked_conditions={"max_far": 4.0, "allow_pops_bonus": True},
    )
    assert _op_by_id(pops_ok, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")["status"] == "ok"

    # With locked allow_pops_bonus=False -> bonus disallowed -> FAR 4.4 > 4.0 -> blocked!
    pops_blk = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=nyc_parcel,
        buildings=nyc_bldg,
        surface_areas_m2={"natural_soil_green": 3500.0},
        pops_area_m2=2000.0,
        locked_conditions={"max_far": 4.0, "allow_pops_bonus": False},
    )
    assert _op_by_id(pops_blk, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")["status"] == "blocked"
    assert "allow_pops_bonus" in pops_blk["locked_conditions_meta"]["clamped_fields"]


# ── 10. OP9: Climate Canyon H/W, West Exposure, Arcade Continuity & Mountain Slope ──


def test_op9_dubai_arid_canyon_and_chongqing_mountain_slope():
    # Dubai: canyon H/W in [1.2, 2.5], west exposure <= 2.5h, arcade >= 60%
    dxb_parcel = _rect_wgs84(DUBAI, 0, 0, 100, 80)
    dxb_road = _line_wgs84(DUBAI, [(-5, -2), (105, -2)])
    # Missing front_road_width_m & arcade_frontage_ratio_pct -> insufficient_data (or blocked on unshaded west)
    # Place shaded courtyard pair where east building is shaded by taller west block, and omit road/arcade
    dxb_miss = evaluate_global_regulations(
        pack_id="mena_arid_courtyard",
        parcel_boundary=dxb_parcel,
        buildings=[
            {"id": "ctx_shade", "role": "context", "geometry": _rect_wgs84(DUBAI, 5, 10, 20, 70), "height_m": 40.0},
            {"id": "prop_east", "role": "proposed", "geometry": _rect_wgs84(DUBAI, 24, 20, 50, 60), "height_m": 24.0},
        ],
        roads=[dxb_road],
    )
    op9_dxb_miss = _op_by_id(dxb_miss, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    assert op9_dxb_miss["status"] == "insufficient_data"
    assert "front_road_width_m" in op9_dxb_miss["missing_inputs"]
    assert "arcade_frontage_ratio_pct" in op9_dxb_miss["missing_inputs"]

    # Full compliant Dubai arid courtyard: H=24m / W=12m -> H/W=2.0 in [1.2, 2.5], west shaded <= 2.5h, arcade 75% >= 60%
    dxb_ok = evaluate_global_regulations(
        pack_id="mena_arid_courtyard",
        parcel_boundary=dxb_parcel,
        buildings=[
            {"id": "ctx_shade", "role": "context", "geometry": _rect_wgs84(DUBAI, 5, 10, 20, 70), "height_m": 40.0},
            {"id": "prop_east", "role": "proposed", "geometry": _rect_wgs84(DUBAI, 24, 20, 50, 60), "height_m": 24.0},
        ],
        roads=[dxb_road],
        front_road_width_m=12.0,
        arcade_frontage_ratio_pct=75.0,
    )
    op9_dxb_ok = _op_by_id(dxb_ok, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    assert op9_dxb_ok["status"] == "ok"
    assert op9_dxb_ok["metrics"]["canyon_hw"] == pytest.approx(2.0, abs=0.05)

    # Violated Dubai: wide 30m road (H/W=0.8 < 1.2), unshaded west facade (~4h > 2.5h), arcade 30% < 60% -> blocked!
    dxb_blk = evaluate_global_regulations(
        pack_id="mena_arid_courtyard",
        parcel_boundary=dxb_parcel,
        buildings=[{"id": "exposed", "geometry": _rect_wgs84(DUBAI, 30, 20, 60, 60), "height_m": 24.0}],
        roads=[dxb_road],
        front_road_width_m=30.0,
        arcade_frontage_ratio_pct=30.0,
    )
    op9_dxb_blk = _op_by_id(dxb_blk, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    assert op9_dxb_blk["status"] == "blocked"
    assert len(op9_dxb_blk["violations"]) == 3

    # Chongqing mountain slope setback: max(4.0, 0.40 * slope_height_m)
    cq_parcel = _rect_wgs84(CHONGQING, 0, 0, 100, 80)
    slope_line = _line_wgs84(CHONGQING, [(-5, 80), (105, 80)])
    # Missing slope_geoms -> strictly insufficient_data
    cq_miss = evaluate_global_regulations(
        pack_id="cn_southwest_mountain",
        parcel_boundary=cq_parcel,
        buildings=[{"id": "cq1", "geometry": _rect_wgs84(CHONGQING, 20, 20, 60, 50), "height_m": 30.0}],
    )
    op9_cq_miss = _op_by_id(cq_miss, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    assert op9_cq_miss["status"] == "insufficient_data"
    assert "slope_geoms" in op9_cq_miss["missing_inputs"]

    # slope_height_m=20.0 -> req = max(4.0, 8.0) = 8.0m; building 5m from slope -> blocked!
    cq_blk = evaluate_global_regulations(
        pack_id="cn_southwest_mountain",
        parcel_boundary=cq_parcel,
        buildings=[{"id": "cq1", "geometry": _rect_wgs84(CHONGQING, 20, 20, 60, 75), "height_m": 30.0}],
        slope_geoms=[slope_line],
        slope_height_m=20.0,
    )
    assert _op_by_id(cq_blk, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")["status"] == "blocked"

    # Building 12m from slope (>= 8.0m) -> ok!
    cq_ok = evaluate_global_regulations(
        pack_id="cn_southwest_mountain",
        parcel_boundary=cq_parcel,
        buildings=[{"id": "cq1", "geometry": _rect_wgs84(CHONGQING, 20, 20, 60, 68), "height_m": 30.0}],
        slope_geoms=[slope_line],
        slope_height_m=20.0,
    )
    assert _op_by_id(cq_ok, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")["status"] == "ok"

    # slope_geoms present but slope_height_m missing -> insufficient_data
    cq_no_h = evaluate_global_regulations(
        pack_id="cn_southwest_mountain",
        parcel_boundary=cq_parcel,
        buildings=[{"id": "cq1", "geometry": _rect_wgs84(CHONGQING, 20, 20, 60, 68), "height_m": 30.0}],
        slope_geoms=[slope_line],
    )
    op9_noh = _op_by_id(cq_no_h, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
    assert op9_noh["status"] == "insufficient_data"
    assert "slope_height_m" in op9_noh["missing_inputs"]


def test_uk_25deg_slant_all_6_baf_weights_and_empty_inputs_insufficient():
    # UK BRE BR 209 25-degree road slant (slope=0.466): at d=5m + W=15m = 20m -> allowed 9.32m; H=18m -> blocked!
    uk_parcel = _rect_wgs84(LONDON, 0, 0, 100, 100)  # 10,000 m2
    uk_road = _line_wgs84(LONDON, [(-5, -2), (105, -2)])
    uk_res = evaluate_global_regulations(
        pack_id="uk_bre_daylight",
        parcel_boundary=uk_parcel,
        buildings=[{"id": "uk1", "geometry": _rect_wgs84(LONDON, 20, 5, 70, 30), "height_m": 18.0}],
        roads=[uk_road],
        front_road_width_m=15.0,
        surface_areas_m2={
            "natural_soil_green": 1000.0,      # 1.0 -> 1000
            "deep_soil_over_slab": 1000.0,     # 0.7 -> 700
            "shallow_soil_over_slab": 1000.0,  # 0.5 -> 500
            "green_roof": 1000.0,              # 0.5 -> 500
            "vertical_greenery": 1000.0,       # 0.3 -> 300
            "permeable_paving": 2000.0,        # 0.3 -> 600 -> total 3600 / 10000 = 0.36 >= 0.35
        },
    )
    assert _op_by_id(uk_res, "OP2_SLANT_SKY_EXPOSURE_PLANE")["status"] == "blocked"
    op8_uk = _op_by_id(uk_res, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    assert op8_uk["status"] == "ok"
    assert op8_uk["metrics"]["baf_score"] == pytest.approx(0.36, abs=0.005)
    assert uk_res["overall_status"] == "blocked"

    # Empty inputs -> overall_status MUST be insufficient_data (never fake ok!)
    empty_all = evaluate_global_regulations(
        pack_id="cn_northeast_severe_cold",
        parcel_boundary=None,
        buildings=[],
    )
    assert empty_all["overall_status"] == "insufficient_data"
    assert empty_all["status"] == "insufficient_data"
    assert empty_all["summary"]["total_operators"] == 9


# ── 11. Spec-Compliance Regression Tests (5 Verified Geometry & Ledger Fixes) ──


def test_regression_op6_nyc_perimeter_podium_side_party_wall_flush_tower_passes():
    """Bug 1: Tower stepped back 6.0m from street edge but flush on perpendicular side party walls must pass OP6."""
    nyc_parcel = _rect_wgs84(NEW_YORK, 0, 0, 100, 100)
    nyc_road = _line_wgs84(NEW_YORK, [(-10, -2), (110, -2)])
    res = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=nyc_parcel,
        buildings=[{
            "id": "ny_party_wall",
            "geometry": _rect_wgs84(NEW_YORK, 20, 4, 80, 54),
            "podium_height_m": 15.0,
            "tower_geometry": _rect_wgs84(NEW_YORK, 20, 10, 80, 50),  # 6.0m from south street, 0m from side walls
            "height_m": 60.0,
        }],
        roads=[nyc_road],
        front_road_width_m=24.0,
    )
    op6 = _op_by_id(res, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")
    assert op6["status"] == "ok"
    assert op6["metrics"]["min_tower_stepback_observed_m"] == pytest.approx(6.0, abs=0.1)


def test_regression_op4_permeability_uses_merged_intervals_not_unmerged_solid():
    """Bug 2: Five 16m blocks with 5m gaps (< 6.0m merge_gap) across 100m parcel yield 0.0% permeability -> blocked."""
    gz_parcel = _rect_wgs84(GUANGZHOU, 0, 0, 100, 80)
    gz_road = _line_wgs84(GUANGZHOU, [(-5, -2), (105, -2)])
    blocks = [
        {"id": f"b{i + 1}", "geometry": _rect_wgs84(GUANGZHOU, x0, 20, x0 + 16, 40), "height_m": 30.0}
        for i, x0 in enumerate((0, 21, 42, 63, 84))
    ]
    res = evaluate_global_regulations(
        pack_id="cn_south_subtropical",
        parcel_boundary=gz_parcel,
        buildings=blocks,
        roads=[gz_road],
    )
    op4 = _op_by_id(res, "OP4_FACADE_WIDTH_AND_PERMEABILITY")
    assert op4["status"] == "blocked"
    assert op4["metrics"]["permeability_pct"] == pytest.approx(0.0, abs=0.01)
    assert any(v["check_kind"] == "facade_permeability" for v in op4["violations"])


def test_regression_op8_overridden_none_baf_with_no_inputs_is_insufficient_data():
    """Bug 3: When min_baf_score is overridden to None on a pack with exempt/POPS caps and no inputs supplied -> insufficient_data."""
    jp_parcel = _rect_wgs84(TOKYO, 0, 0, 60, 60)
    res = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "j1", "geometry": _rect_wgs84(TOKYO, 15, 15, 45, 45), "height_m": 24.0}],
        custom_overrides={"min_baf_score": None},
    )
    op8 = _op_by_id(res, "OP8_BIOTOPE_GNPR_AND_GFA_EXEMPTION_BONUS")
    assert op8["status"] == "insufficient_data"
    assert set(op8["missing_inputs"]) >= {"exempt_gfa_m2", "pops_area_m2"}


def test_regression_op5_u_shaped_courtyard_measures_wings_only_not_courtyard_gap():
    """Bug 4: U-shaped Berlin courtyard with wings [10,30] and [60,80] along 100m street measures 40% (blocked < 65%)."""
    ber_parcel = _rect_wgs84(BERLIN, 0, 0, 100, 80)
    ber_road = _line_wgs84(BERLIN, [(-5, -2), (105, -2)])
    u_court = _poly_wgs84(
        BERLIN,
        [(10, 2), (30, 2), (30, 15), (60, 15), (60, 2), (80, 2), (80, 30), (10, 30), (10, 2)],
    )
    res = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{"id": "u1", "geometry": u_court, "height_m": 20.0}],
        roads=[ber_road],
    )
    op5 = _op_by_id(res, "OP5_BUILD_TO_ZONE_FRONTAGE")
    assert op5["status"] == "blocked"
    assert op5["metrics"]["frontage_ratio_pct"] == pytest.approx(40.0, abs=0.5)

    # Also verify _iter_polygons recursively extracts polygons from mixed GeometryCollection
    gc = GeometryCollection([
        box(0, 0, 2, 2),
        LineString([(4, 0), (8, 0)]),
        MultiPolygon([box(10, 0, 12, 2), box(14, 0, 16, 2)]),
    ])
    polys = _iter_polygons(gc)
    assert len(polys) == 3
    assert sum(p.area for p in polys) == pytest.approx(12.0)


def test_regression_op3_articulated_podium_tower_abstand_op1_nonpos_road_and_real_db_lock(tmp_path: Path):
    """Bug 5: Articulated podium+tower Abstandsflächen, OP1 non-positive road width, and real PlanningConditionsLedgerStore lock."""
    # (a) Berlin articulated podium (12m at 5m >= 0.4*12=4.8m) + tower (50m at 25m >= 0.4*50=20m) -> OP3 ok!
    ber_parcel = _rect_wgs84(BERLIN, 0, 0, 100, 100)
    ber_road = _line_wgs84(BERLIN, [(-5, -2), (105, -2)])
    ber_res = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=ber_parcel,
        buildings=[{
            "id": "ber_art",
            "geometry": _rect_wgs84(BERLIN, 5, 5, 95, 95),
            "podium_height_m": 12.0,
            "tower_geometry": _rect_wgs84(BERLIN, 25, 25, 75, 75),
            "height_m": 50.0,
        }],
        roads=[ber_road],
    )
    assert _op_by_id(ber_res, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")["status"] == "ok"

    # (b) OP1 with k_w > 0 and non-positive front_road_width_m=0.0 -> strictly insufficient_data
    op1_zero = evaluate_global_regulations(
        pack_id="cn_east_yangtze",
        parcel_boundary=_rect_wgs84(SHANGHAI, 0, 0, 100, 100),
        buildings=[{"id": "s1", "geometry": _rect_wgs84(SHANGHAI, 20, 20, 80, 80), "height_m": 24.0}],
        roads=[_line_wgs84(SHANGHAI, [(-5, -2), (105, -2)])],
        front_road_width_m=0.0,
        custom_overrides={"setback_road_k_w": 0.25},
    )
    op1_z = _op_by_id(op1_zero, "OP1_PIECEWISE_SETBACK")
    assert op1_z["status"] == "insufficient_data"
    assert "front_road_width_m" in op1_z["missing_inputs"]

    # (c) Real PlanningConditionsLedgerStore DB lock enforces min_setback_m=15.0 & max_far=2.5 via folder+project_id
    pid = "l6a_real_lock_site"
    folder = tmp_path / pid
    folder.mkdir(parents=True)
    ledger = PlanningConditionsLedgerStore(folder, pid)
    locked = ledger.lock_conditions(
        conditions={"min_setback_m": 15.0, "max_far": 2.5},
        provenance=[],
        note="规划师人工锁定测试",
    )
    assert locked["status"] == "locked"

    # Even if caller passes weaker dict or None, DB-locked conditions win and block 10m setback & 3.6 FAR!
    jp_parcel = _rect_wgs84(TOKYO, 0, 0, 50, 50)  # 2500 m2
    jp_road = _line_wgs84(TOKYO, [(-5, -2), (55, -2)])
    db_res = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "j1", "geometry": _rect_wgs84(TOKYO, 10, 10, 40, 40), "height_m": 30.0, "floors": 10}],
        roads=[jp_road],
        front_road_width_m=8.0,  # road-FAR cap 4.8, but DB-locked max_far=2.5 clamps it!
        locked_conditions={"min_setback_m": 3.0, "max_far": 6.0},  # attempted caller relaxation!
        folder=folder,
        project_id=pid,
    )
    assert db_res["locked_conditions_meta"]["locked_active"] is True
    assert db_res["locked_conditions_meta"]["locked_revision"] == locked["revision"]
    assert db_res["locked_conditions_meta"]["conditions_digest"] == locked["conditions_digest"]
    assert _op_by_id(db_res, "OP1_PIECEWISE_SETBACK")["status"] == "blocked"
    assert _op_by_id(db_res, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")["status"] == "blocked"
    assert {"min_setback_m", "max_far"} <= set(db_res["locked_conditions_meta"]["clamped_fields"])


# ── 12. Stage 2 Code Quality Review Hardening Tests ──


def test_stage2_rejects_none_on_mandatory_parameters(tmp_path: Path):
    """Critical #1: None overrides on mandatory parameters must raise ValueError and never poison profile store."""
    for mandatory_key in (
        "setback_road_b0_m",
        "setback_road_h0_m",
        "setback_road_k_h",
        "setback_road_k_w",
        "setback_lot_b0_m",
        "setback_lot_h0_m",
        "setback_lot_k_h",
        "sep_alpha_h",
        "sep_d0_m",
        "sep_gable_multi_m",
        "sep_gable_high_m",
        "max_continuous_facade_width_m",
    ):
        with pytest.raises(ValueError, match=f"INVALID_PACK_PARAMETER:{mandatory_key}"):
            load_global_regulation_pack("cn_east_yangtze", overrides={mandatory_key: None})

    folder = tmp_path / "l6a_none_guard"
    folder.mkdir(parents=True)
    store = LocalRegulationProfileStore(folder, "l6a_none_guard")
    with pytest.raises(ValueError, match="INVALID_PACK_PARAMETER:setback_road_b0_m"):
        store.save_profile("cn_east_yangtze", custom_overrides={"setback_road_b0_m": None})
    assert store.get_profile() is None


def test_stage2_op4_facade_merge_gap_zero_vs_none_default():
    """Important #4: facade_merge_gap_m=0.0 must be preserved (not treated as falsy 6.0), while None defaults to 6.0."""
    gz_parcel = _rect_wgs84(GUANGZHOU, 0, 0, 120, 80)
    gz_road = _line_wgs84(GUANGZHOU, [(-5, -2), (125, -2)])
    # Two 35m blocks with a 4m gap (x=10..45 and x=49..84)
    bldgs = [
        {"id": "w1", "geometry": _rect_wgs84(GUANGZHOU, 10, 20, 45, 40), "height_m": 40.0},
        {"id": "w2", "geometry": _rect_wgs84(GUANGZHOU, 49, 20, 84, 40), "height_m": 40.0},
    ]

    # Explicit 0.0 -> 4m gap is NOT merged -> max_merged_width_m = 35m <= 60m -> ok!
    res_zero = evaluate_global_regulations(
        pack_id="cn_south_subtropical",
        parcel_boundary=gz_parcel,
        buildings=bldgs,
        roads=[gz_road],
        custom_overrides={"facade_merge_gap_m": 0.0},
    )
    op4_zero = _op_by_id(res_zero, "OP4_FACADE_WIDTH_AND_PERMEABILITY")
    assert op4_zero["status"] == "ok"
    assert op4_zero["metrics"]["facade_merge_gap_m"] == pytest.approx(0.0)
    assert op4_zero["metrics"]["max_merged_width_m"] == pytest.approx(35.0, abs=0.5)

    # Explicit None -> defaults to 6.0 -> 4m gap IS merged -> max_merged_width_m = 74m > 60m -> blocked!
    res_none = evaluate_global_regulations(
        pack_id="cn_south_subtropical",
        parcel_boundary=gz_parcel,
        buildings=bldgs,
        roads=[gz_road],
        custom_overrides={"facade_merge_gap_m": None},
    )
    op4_none = _op_by_id(res_none, "OP4_FACADE_WIDTH_AND_PERMEABILITY")
    assert op4_none["status"] == "blocked"
    assert op4_none["metrics"]["facade_merge_gap_m"] == pytest.approx(6.0)
    assert op4_none["metrics"]["max_merged_width_m"] == pytest.approx(74.0, abs=0.5)


def test_stage2_cross_field_range_validation_and_op9_arcade_bounds():
    """Important #5: Cross-field min<=max, percentage [0,100], hour [0,24], and OP9 arcade bounds."""
    # Inverted ranges
    with pytest.raises(ValueError):
        load_global_regulation_pack(
            "eu_continental_baunvo",
            overrides={"btz_min_setback_m": 10.0, "btz_max_setback_m": 4.0},
        )
    with pytest.raises(ValueError):
        load_global_regulation_pack(
            "eu_continental_baunvo",
            overrides={"btz_min_frontage_pct": 90.0, "btz_max_frontage_pct": 60.0},
        )
    with pytest.raises(ValueError):
        load_global_regulation_pack(
            "mena_arid_courtyard",
            overrides={"target_canyon_hw_min": 3.0, "target_canyon_hw_max": 1.5},
        )

    # Out-of-range percentages (> 100)
    for pct_key in (
        "min_permeability_pct",
        "btz_min_frontage_pct",
        "btz_max_frontage_pct",
        "max_tower_coverage_pct",
        "min_arcade_continuity_pct",
    ):
        with pytest.raises(ValueError):
            load_global_regulation_pack("mena_arid_courtyard", overrides={pct_key: 120.0})
    with pytest.raises(ValueError):
        load_global_regulation_pack("cn_northeast_severe_cold", overrides={"min_open_space_sun_pct": 110.0})

    # Out-of-range hours (> 24)
    for hr_key in (
        "shadow_isochrone_5m_max_h",
        "shadow_isochrone_10m_max_h",
        "max_west_exposure_hours",
        "required_hours",
    ):
        with pytest.raises(ValueError):
            load_global_regulation_pack("jp_bsa_slant_shadow", overrides={hr_key: 25.0})

    # OP9 rejects out-of-range arcade_frontage_ratio_pct (150% or -5%) as insufficient_data (never fake ok!)
    dxb_parcel = _rect_wgs84(DUBAI, 0, 0, 100, 80)
    dxb_road = _line_wgs84(DUBAI, [(-5, -2), (105, -2)])
    shaded_bldgs = [
        {"id": "ctx_shade", "role": "context", "geometry": _rect_wgs84(DUBAI, 5, 10, 20, 70), "height_m": 40.0},
        {"id": "prop_east", "role": "proposed", "geometry": _rect_wgs84(DUBAI, 24, 20, 50, 60), "height_m": 24.0},
    ]
    for bad_arcade in (150.0, -5.0):
        res_bad = evaluate_global_regulations(
            pack_id="mena_arid_courtyard",
            parcel_boundary=dxb_parcel,
            buildings=shaded_bldgs,
            roads=[dxb_road],
            front_road_width_m=12.0,
            arcade_frontage_ratio_pct=bad_arcade,
        )
        op9_bad = _op_by_id(res_bad, "OP9_CLIMATE_ARCADE_CANYON_AND_SLOPE_SAFETY")
        assert op9_bad["status"] == "insufficient_data"
        assert "arcade_frontage_ratio_pct" in op9_bad["missing_inputs"]


def test_stage2_op6_degenerate_tiny_parcel_is_insufficient_data():
    """Important #6: Degenerate parcel_area <= 1e-6 must emit insufficient_data instead of 0.0 / fake ok."""
    tiny_nyc = _rect_wgs84(NEW_YORK, 0.0, 0.0, 0.0005, 0.0005)  # 2.5e-7 m² <= 1e-6
    res_nyc = evaluate_global_regulations(
        pack_id="us_sky_exposure_fbc",
        parcel_boundary=tiny_nyc,
        buildings=[{"id": "n1", "geometry": _rect_wgs84(NEW_YORK, 10, 10, 30, 30), "height_m": 30.0}],
    )
    op6_nyc = _op_by_id(res_nyc, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")
    assert op6_nyc["status"] == "insufficient_data"
    assert "parcel_boundary" in op6_nyc["missing_inputs"]
    assert op6_nyc["metrics"]["tower_coverage_pct"] is None

    tiny_jp = _rect_wgs84(TOKYO, 0.0, 0.0, 0.0005, 0.0005)  # 2.5e-7 m² <= 1e-6
    res_jp = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=tiny_jp,
        buildings=[{"id": "j1", "geometry": _rect_wgs84(TOKYO, 10, 10, 30, 30), "height_m": 18.0}],
        front_road_width_m=10.0,
    )
    op6_jp = _op_by_id(res_jp, "OP6_TOWER_COVERAGE_AND_ROAD_FAR")
    assert op6_jp["status"] == "insufficient_data"
    assert "parcel_boundary" in op6_jp["missing_inputs"]
    assert op6_jp["metrics"]["actual_far"] is None


def test_stage2_op2_unrelated_edge_encroachment_and_floor_normalization():
    """Minor #10 & #11: Unrelated edge encroachment must not negate distance on opposite slant plane; floors=0.3 -> >=1."""
    jp_parcel = _rect_wgs84(TOKYO, 0, 0, 80, 80)
    jp_road = _line_wgs84(TOKYO, [(-5, -2), (85, -2)])
    # Building encroaches 2m south past road edge (y=-2..15) with H=16m:
    # - Road slant allows 0 + 1.5*(-2 + 12) = 15.0m -> road breach ~1m
    # - North poleward edge is 65m away -> allows 10 + 1.25*65 = 91.25m -> MUST NOT trigger poleward breach!
    res = evaluate_global_regulations(
        pack_id="jp_bsa_slant_shadow",
        parcel_boundary=jp_parcel,
        buildings=[{"id": "enc1", "geometry": _rect_wgs84(TOKYO, 25, -2, 55, 15), "height_m": 16.0, "floors": 0.3}],
        roads=[jp_road],
        front_road_width_m=12.0,
    )
    op2 = _op_by_id(res, "OP2_SLANT_SKY_EXPOSURE_PLANE")
    assert op2["status"] == "blocked"
    plane_types = {v["plane_type"] for v in op2["violations"]}
    assert "road" in plane_types
    assert "poleward" not in plane_types
    # floors=0.3 must normalize to >= 1 floor so GFA > 0
    assert res["summary"]["total_gfa_m2"] > 400.0


def test_stage2_500_buildings_performance_and_overlay_caps():
    """Important #2, #3 & Minor #9: 500-building district evaluation finishes in < 3.0s with bounded overlay features."""
    lon0, lat0 = BERLIN
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin = plane.project(Point(lon0, lat0))

    parcel = plane.output(box(origin.x, origin.y, origin.x + 1200.0, origin.y + 960.0))
    road = plane.output(LineString([(origin.x - 10.0, origin.y - 2.0), (origin.x + 1210.0, origin.y - 2.0)]))

    buildings = []
    idx = 0
    for row in range(20):
        for col in range(25):
            idx += 1
            x0 = 20.0 + col * 46.0
            y0 = 20.0 + row * 46.0
            buildings.append({
                "id": f"b_{idx}",
                "geometry": plane.output(box(origin.x + x0, origin.y + y0, origin.x + x0 + 24.0, origin.y + y0 + 20.0)),
                "height_m": 21.0,
                "floors": 7,
            })
    assert len(buildings) == 500

    t0 = time.perf_counter()
    res = evaluate_global_regulations(
        pack_id="eu_continental_baunvo",
        parcel_boundary=parcel,
        buildings=buildings,
        roads=[road],
        front_road_width_m=24.0,
        surface_areas_m2={"natural_soil_green": 500_000.0},
    )
    elapsed = time.perf_counter() - t0

    assert elapsed < 3.0, f"500-building evaluation took {elapsed:.2f}s (expected < 3.0s)"
    op3 = _op_by_id(res, "OP3_PROPORTIONAL_SEPARATION_ABSTAND")
    assert op3["metrics"]["checked_pairs"] == 500 * 499 // 2
    assert len(res["overlay_geojson"]["features"]) <= 1200


def test_cached_shadow_samples_preserve_original_shapes():
    from shapely.geometry import MultiPolygon, Polygon, box

    from desktop.backend.harness_planning.local_regulations import _prepare_shadow_parts, _sample_shadows
    from desktop.backend.harness_planning.sunlight_fire import cast_shadow_polygon

    shapes = [
        box(0, 0, 24, 20),
        Polygon([(0, 0), (9, 0), (9, 1), (1, 1), (1, 5), (0, 5)]),
        box(0, 0, 10, 10).difference(box(2, 2, 4, 4)),
        MultiPolygon([box(0, 0, 1, 1), box(3, 2, 5, 4)]),
    ]
    parts = _prepare_shadow_parts([{"parts": [(g, 21.0, None) for g in shapes]}])
    for altitude, azimuth in [(0, 0), (5, 210), (34, 91), (89, 145)]:
        results = _sample_shadows(parts, altitude, azimuth)
        for geom, actual in zip(shapes, results, strict=True):
            expected = cast_shadow_polygon(geom, 21.0, altitude, azimuth)
            assert actual.equals(expected)
