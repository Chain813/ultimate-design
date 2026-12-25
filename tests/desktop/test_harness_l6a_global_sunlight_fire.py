"""L6-A Task 2 TDD Tests: Global 4-Day Solar Astronomy, Hemisphere Facade Flipping,
Dual-Track Off-Site Sunlight Non-Worsening (2.5D <-> 3D Trimesh), & GB 50016 §7.2 Rescue Pads.

Covers:
  - 6 global cities: Changchun (dahan), Tokyo (dongzhi), London (equinox),
    New York (winter_solstice_north), Singapore (equatorial + west facade exposure),
    Sydney (southern hemisphere winter_solstice_south June 21 + north-facade flip).
  - Two-pass off-site sunlight non-worsening: NEWLY_SUBSTANDARD, WORSENED_EXISTING_SUBSTANDARD,
    unworsened existing substandard -> ok, require_verified_use -> insufficient_data,
    context_sensitivity_overrides, special_sensitive winter solstice 3h vs commercial_exempt,
    and is_old_city_renewal dahan 1h relaxation.
  - GB 50016 §7.2 high-rise fire rescue staging pad (15m/20m x 10m): spacious parcel pass,
    tight parcel block, >4m podium protrusion block, absent parcel -> insufficient_data.
  - Articulated podium-tower differential fire separation (6m / 9m / 13m) & shadow casting.
  - 3D Trimesh raytrace global days, southern hemisphere flip, offsite_sunlight_3d,
    compare_25d_vs_3d_sunlight, and modeling router 5-day Literal schemas.
"""
from __future__ import annotations

from pydantic import ValidationError
import pytest
from shapely.geometry import Point, box

from desktop.backend.harness_modeling.mesh_3d import (
    _sample_south_facade_points_3d,
    compare_25d_vs_3d_sunlight,
    raytrace_scene_3d,
)
from desktop.backend.harness_modeling.scene_ir import build_scene_ir_from_geometries
from desktop.backend.harness_planning.sunlight_fire import (
    STANDARD_DAYS,
    _resolve_hemisphere,
    _sample_equatorward_facade_points,
    _sample_south_facade_points,
    _sample_west_facade_points,
    solve_sunlight_and_fire,
)
from desktop.backend.harness_r0 import spatial
from desktop.backend.routers.harness_modeling import (
    BlenderExportBody,
    BridgeSyncBody,
    Raytrace3DBody,
    SketchUpExportBody,
)

# 6 Global Benchmark Cities
CHANGCHUN = (125.32, 43.88)
TOKYO = (139.69, 35.68)
LONDON = (-0.13, 51.51)
NEW_YORK = (-74.01, 40.71)
SINGAPORE = (103.82, 1.35)
SYDNEY = (151.21, -33.87)
BEIJING = (116.40, 39.90)


def _rect_wgs84(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict:
    """Build a WGS-84 Polygon from local metric offsets (meters) around (lon0, lat0)."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


# ── 1. Global 4-Day Solar Astronomy & Hemisphere-Adaptive Facade Flipping ──

def test_standard_days_catalog_and_hemisphere_helpers():
    for key in ("dahan", "dongzhi", "winter_solstice_north", "winter_solstice_south", "equinox"):
        assert key in STANDARD_DAYS

    assert STANDARD_DAYS["winter_solstice_north"]["declination_deg"] == pytest.approx(-23.44, abs=1e-4)
    assert STANDARD_DAYS["winter_solstice_south"]["declination_deg"] == pytest.approx(23.44, abs=1e-4)
    assert STANDARD_DAYS["equinox"]["declination_deg"] == pytest.approx(0.0, abs=1e-4)

    assert _resolve_hemisphere(43.88) == "northern"
    assert _resolve_hemisphere(1.35) == "equatorial"
    assert _resolve_hemisphere(-5.0) == "equatorial"
    assert _resolve_hemisphere(-33.87) == "southern"

    rect = box(0.0, 0.0, 20.0, 10.0)
    north_hem_pts = _sample_equatorward_facade_points(rect, lat_deg=35.0)
    compat_south_pts = _sample_south_facade_points(rect)
    south_hem_pts = _sample_equatorward_facade_points(rect, lat_deg=-33.87)
    west_pts = _sample_west_facade_points(rect)

    assert len(north_hem_pts) == len(compat_south_pts) >= 3
    assert all(pt.y < 0.0 for pt in north_hem_pts)
    assert all(pt.y > 10.0 for pt in south_hem_pts)
    assert len(west_pts) >= 3
    assert all(pt.x < 0.0 for pt in west_pts)


@pytest.mark.parametrize(
    ("city_name", "lon", "lat", "day_key", "expected_hemisphere", "expected_noon_alt", "expect_west"),
    [
        ("Changchun", CHANGCHUN[0], CHANGCHUN[1], "dahan", "northern", 90.0 - 43.88 - 20.1, False),
        ("Tokyo", TOKYO[0], TOKYO[1], "dongzhi", "northern", 90.0 - 35.68 - 23.44, False),
        ("London", LONDON[0], LONDON[1], "equinox", "northern", 90.0 - 51.51, False),
        ("NewYork", NEW_YORK[0], NEW_YORK[1], "winter_solstice_north", "northern", 90.0 - 40.71 - 23.44, False),
        ("Singapore", SINGAPORE[0], SINGAPORE[1], "equinox", "equatorial", 90.0 - 1.35, True),
        ("Sydney", SYDNEY[0], SYDNEY[1], "winter_solstice_south", "southern", 90.0 - 33.87 - 23.44, False),
    ],
)
def test_six_global_cities_solar_astronomy_and_west_exposure(
    city_name,
    lon,
    lat,
    day_key,
    expected_hemisphere,
    expected_noon_alt,
    expect_west,
):
    res = solve_sunlight_and_fire(
        buildings=[{
            "id": f"b_{city_name}",
            "geometry": _rect_wgs84(lon, lat, -10, -10, 10, 10),
            "height_m": 20.0,
            "is_residential": True,
        }],
        standard_day=day_key,
    )
    assert res["hemisphere"] == expected_hemisphere
    assert res["standard_day"] == day_key
    assert res["noon_solar_altitude_deg"] == pytest.approx(expected_noon_alt, abs=0.25)
    row = res["sunlight"]["buildings"][0]
    if expect_west:
        assert row["west_facade_exposure_hours"] is not None
        assert row["west_facade_exposure_hours"] >= 2.5
    else:
        assert row["west_facade_exposure_hours"] is None


def test_sydney_southern_hemisphere_north_blocker_vs_south_clear():
    lon, lat = SYDNEY
    # In Sydney on June 21 (winter_solstice_south), sun is in the NORTH -> a tall tower to the NORTH blocks!
    blocked = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "north_tower",
                "geometry": _rect_wgs84(lon, lat, -40, 26, 40, 42),
                "height_m": 50.0,
                "sensitivity": "commercial_exempt",
            },
            {
                "id": "south_res",
                "geometry": _rect_wgs84(lon, lat, -12, 0, 12, 12),
                "height_m": 18.0,
                "sensitivity": "residential",
            },
        ],
        standard_day="winter_solstice_south",
        required_hours=2.0,
    )
    assert blocked["hemisphere"] == "southern"
    assert blocked["sunlight"]["status"] == "blocked"
    s_row = blocked["sunlight"]["buildings"][0]
    assert s_row["building_id"] == "south_res"
    assert s_row["sunshine_hours"] < 2.0
    assert s_row["dominant_blocker_id"] == "north_tower"

    # Flip: putting the same tall tower to the SOUTH of the residential building leaves north facade unobstructed!
    clear = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "south_tower",
                "geometry": _rect_wgs84(lon, lat, -40, -30, 40, -14),
                "height_m": 50.0,
                "sensitivity": "commercial_exempt",
            },
            {
                "id": "north_res",
                "geometry": _rect_wgs84(lon, lat, -12, 0, 12, 12),
                "height_m": 18.0,
                "sensitivity": "residential",
            },
        ],
        standard_day="winter_solstice_south",
        required_hours=2.0,
    )
    assert clear["hemisphere"] == "southern"
    assert clear["sunlight"]["status"] == "ok"
    n_row = clear["sunlight"]["buildings"][0]
    assert n_row["sunshine_hours"] >= 5.0


def test_singapore_west_facade_shading_reduces_west_exposure():
    lon, lat = SINGAPORE
    unobstructed = solve_sunlight_and_fire(
        buildings=[{
            "id": "target",
            "geometry": _rect_wgs84(lon, lat, 0, -10, 20, 10),
            "height_m": 18.0,
        }],
        standard_day="equinox",
    )
    shaded = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "target",
                "geometry": _rect_wgs84(lon, lat, 0, -10, 20, 10),
                "height_m": 18.0,
            },
            {
                "id": "west_wall",
                "geometry": _rect_wgs84(lon, lat, -22, -30, -8, 30),
                "height_m": 60.0,
                "sensitivity": "commercial_exempt",
            },
        ],
        standard_day="equinox",
    )
    w_clear = unobstructed["sunlight"]["buildings"][0]["west_facade_exposure_hours"]
    w_shaded = shaded["sunlight"]["buildings"][0]["west_facade_exposure_hours"]
    assert w_clear is not None and w_shaded is not None
    assert w_shaded < w_clear - 1.0


# ── 2. Two-Pass Off-Site Sunlight Non-Worsening & Sensitivity Policies ──

def test_offsite_newly_substandard_and_worsened_existing_substandard():
    lon, lat = BEIJING
    # Case A: Clean context neighbor (baseline >= 2h) pushed below 2h by tall proposed south tower -> NEWLY_SUBSTANDARD
    newly = solve_sunlight_and_fire(
        buildings=[{
            "id": "prop_tower",
            "geometry": _rect_wgs84(lon, lat, -40, 0, 40, 16),
            "height_m": 50.0,
            "sensitivity": "commercial_exempt",
        }],
        context_buildings=[{
            "id": "ctx_north",
            "geometry": _rect_wgs84(lon, lat, -12, 26, 12, 38),
            "height_m": 18.0,
            "sensitivity": "residential",
            "use_verified": True,
        }],
        standard_day="dahan",
        required_hours=2.0,
    )
    off = newly["offsite_sunlight"]
    assert off["status"] == "blocked"
    assert off["checked_count"] == 1
    assert off["impacted_count"] == 1
    assert off["blocked_count"] == 1
    row = off["buildings"][0]
    assert row["baseline_hours"] >= 2.0
    assert row["post_hours"] < 2.0
    assert row["delta_hours"] < 0.0
    assert row["violation_type"] == "NEWLY_SUBSTANDARD"
    assert newly["status"] == "blocked"
    assert newly["reason_code"] == "OFFSITE_SUNLIGHT_WORSENED"

    # Case B: Context neighbor ALREADY substandard due to existing south-west context block (baseline = 1.25h < 2.0h)
    ctx_existing = [
        {
            "id": "ctx_old_blocker",
            "geometry": _rect_wgs84(lon, lat, -55, 0, 5, 16),
            "height_m": 45.0,
            "sensitivity": "commercial_exempt",
        },
        {
            "id": "ctx_victim",
            "geometry": _rect_wgs84(lon, lat, -12, 34, 12, 46),
            "height_m": 18.0,
            "sensitivity": "residential",
            "use_verified": True,
        },
    ]
    # B1: Proposed building far away (no worsening) -> must NOT block!
    no_worsen = solve_sunlight_and_fire(
        buildings=[{
            "id": "prop_far",
            "geometry": _rect_wgs84(lon, lat, 120, 120, 140, 135),
            "height_m": 18.0,
            "sensitivity": "residential",
        }],
        context_buildings=ctx_existing,
        standard_day="dahan",
        required_hours=2.0,
    )
    off_ok = no_worsen["offsite_sunlight"]
    assert off_ok["status"] == "ok"
    assert off_ok["blocked_count"] == 0
    v_ok = off_ok["buildings"][0]
    assert v_ok["baseline_hours"] < 2.0
    assert v_ok["post_hours"] == pytest.approx(v_ok["baseline_hours"], abs=1e-4)
    assert v_ok["violation_type"] is None
    assert no_worsen["status"] == "ok"

    # B2: Proposed east-south tower cuts remaining morning sun -> WORSENED_EXISTING_SUBSTANDARD!
    worsened = solve_sunlight_and_fire(
        buildings=[{
            "id": "prop_east_wing",
            "geometry": _rect_wgs84(lon, lat, 6, 0, 55, 16),
            "height_m": 50.0,
            "sensitivity": "commercial_exempt",
        }],
        context_buildings=ctx_existing,
        standard_day="dahan",
        required_hours=2.0,
    )
    off_bad = worsened["offsite_sunlight"]
    assert off_bad["status"] == "blocked"
    v_bad = off_bad["buildings"][0]
    assert v_bad["baseline_hours"] < 2.0
    assert v_bad["post_hours"] < v_bad["baseline_hours"]
    assert v_bad["violation_type"] == "WORSENED_EXISTING_SUBSTANDARD"
    assert worsened["status"] == "blocked"


def test_offsite_require_verified_use_policy_and_overrides():
    lon, lat = BEIJING
    prop = [{
        "id": "prop_tower",
        "geometry": _rect_wgs84(lon, lat, -40, 0, 40, 16),
        "height_m": 50.0,
        "sensitivity": "commercial_exempt",
    }]
    # Untagged context building (no sensitivity, no is_residential, no use_verified)
    ctx_untagged = [{
        "id": "ctx_unknown",
        "geometry": _rect_wgs84(lon, lat, -12, 26, 12, 38),
        "height_m": 18.0,
    }]

    unverified = solve_sunlight_and_fire(
        buildings=prop,
        context_buildings=ctx_untagged,
        standard_day="dahan",
        untagged_context_policy="require_verified_use",
    )
    off_u = unverified["offsite_sunlight"]
    assert off_u["status"] == "insufficient_data"
    assert "ctx_unknown" in off_u["unverified_impacted_building_ids"]
    assert off_u["buildings"][0]["violation_type"] == "UNVERIFIED_IMPACTED_CONTEXT"
    assert unverified["status"] == "insufficient_data"

    # Override as commercial_exempt -> no longer blocks or flags insufficient_data
    overridden_exempt = solve_sunlight_and_fire(
        buildings=prop,
        context_buildings=ctx_untagged,
        standard_day="dahan",
        untagged_context_policy="require_verified_use",
        context_sensitivity_overrides={"ctx_unknown": {"sensitivity": "commercial_exempt"}},
    )
    assert overridden_exempt["offsite_sunlight"]["blocked_count"] == 0
    assert overridden_exempt["offsite_sunlight"]["status"] in ("not_applicable", "ok")

    # Override as verified residential -> resolves cleanly to blocked
    overridden_res = solve_sunlight_and_fire(
        buildings=prop,
        context_buildings=ctx_untagged,
        standard_day="dahan",
        untagged_context_policy="require_verified_use",
        context_sensitivity_overrides={"ctx_unknown": {"sensitivity": "residential"}},
    )
    assert overridden_res["offsite_sunlight"]["status"] == "blocked"
    assert overridden_res["offsite_sunlight"]["buildings"][0]["use_verified"] is True
    assert overridden_res["offsite_sunlight"]["buildings"][0]["violation_type"] == "NEWLY_SUBSTANDARD"


def test_offsite_special_sensitive_winter_solstice_3h_vs_commercial_exempt():
    lon, lat = BEIJING
    # Moderate blocker 45m north distance: leaves >2.0h on dahan, but drops dongzhi below 3.0h!
    prop = [{
        "id": "prop_mid",
        "geometry": _rect_wgs84(lon, lat, -30, 0, 30, 15),
        "height_m": 32.0,
        "sensitivity": "commercial_exempt",
    }]
    ctx_geom = _rect_wgs84(lon, lat, -10, 48, 10, 60)

    sens_res = solve_sunlight_and_fire(
        buildings=prop,
        context_buildings=[{
            "id": "ctx_kindergarten",
            "geometry": ctx_geom,
            "height_m": 12.0,
            "sensitivity": "special_sensitive",
            "use_verified": True,
        }],
        standard_day="dahan",
        required_hours=2.0,
    )
    ss_row = sens_res["offsite_sunlight"]["buildings"][0]
    assert ss_row["standard_day_evaluated"] == "dongzhi"
    assert ss_row["required_hours"] == pytest.approx(3.0)
    assert ss_row["baseline_hours"] >= 3.0
    assert ss_row["post_hours"] < 3.0
    assert sens_res["offsite_sunlight"]["status"] == "blocked"
    assert ss_row["violation_type"] == "NEWLY_SUBSTANDARD"

    # Same building marked commercial_exempt -> completely exempt!
    comm_res = solve_sunlight_and_fire(
        buildings=prop,
        context_buildings=[{
            "id": "ctx_mall",
            "geometry": ctx_geom,
            "height_m": 12.0,
            "sensitivity": "commercial_exempt",
            "use_verified": True,
        }],
        standard_day="dahan",
        required_hours=2.0,
    )
    assert comm_res["offsite_sunlight"]["checked_count"] == 0
    assert comm_res["offsite_sunlight"]["blocked_count"] == 0
    assert comm_res["status"] != "blocked"

    # Southern hemisphere (Sydney) special_sensitive evaluates on winter_solstice_south with 3.0h requirement
    syd_lon, syd_lat = SYDNEY
    syd_sens = solve_sunlight_and_fire(
        buildings=[{
            "id": "syd_prop_north",
            "geometry": _rect_wgs84(syd_lon, syd_lat, -30, 35, 30, 50),
            "height_m": 38.0,
            "sensitivity": "commercial_exempt",
        }],
        context_buildings=[{
            "id": "syd_school",
            "geometry": _rect_wgs84(syd_lon, syd_lat, -10, 0, 10, 12),
            "height_m": 12.0,
            "sensitivity": "special_sensitive",
            "use_verified": True,
        }],
        standard_day="equinox",
        required_hours=2.0,
    )
    syd_row = syd_sens["offsite_sunlight"]["buildings"][0]
    assert syd_row["standard_day_evaluated"] == "winter_solstice_south"
    assert syd_row["required_hours"] == pytest.approx(3.0)
    assert syd_row["post_hours"] < syd_row["baseline_hours"]


def test_old_city_renewal_dahan_relaxation_to_1h():
    lon, lat = BEIJING
    # Geometry leaving 1.5h on dahan (<2.0h standard, >=1.0h old-city renewal)
    bldgs = [
        {
            "id": "south_b",
            "geometry": _rect_wgs84(lon, lat, -28, 0, 28, 14),
            "height_m": 36.0,
            "sensitivity": "commercial_exempt",
        },
        {
            "id": "north_r",
            "geometry": _rect_wgs84(lon, lat, -10, 40, 10, 52),
            "height_m": 18.0,
            "sensitivity": "residential",
        },
    ]
    normal = solve_sunlight_and_fire(buildings=bldgs, standard_day="dahan", is_old_city_renewal=False)
    old_city = solve_sunlight_and_fire(buildings=bldgs, standard_day="dahan", is_old_city_renewal=True)

    assert normal["old_city_relaxation_applied"] is False
    assert normal["required_hours"] == pytest.approx(2.0)
    assert old_city["old_city_relaxation_applied"] is True
    assert old_city["required_hours"] == pytest.approx(1.0)
    h_sun = normal["sunlight"]["buildings"][0]["sunshine_hours"]
    assert 1.0 <= h_sun < 2.0, f"Test fixture expected 1.0 <= sun_h < 2.0, got {h_sun}"
    assert normal["sunlight"]["status"] == "blocked"
    assert old_city["sunlight"]["status"] == "ok"


def test_onsite_special_sensitive_winter_solstice_3h_not_relaxed_by_old_city():
    lon, lat = BEIJING
    # Moderate south blocker: leaves >= 2.0h on dahan, but drops dongzhi below 3.0h!
    bldgs = [
        {
            "id": "south_comm",
            "geometry": _rect_wgs84(lon, lat, -30, 0, 30, 15),
            "height_m": 32.0,
            "sensitivity": "commercial_exempt",
        },
        {
            "id": "onsite_kindergarten",
            "geometry": _rect_wgs84(lon, lat, -10, 48, 10, 60),
            "height_m": 12.0,
            "sensitivity": "special_sensitive",
        },
        {
            "id": "onsite_res_clear",
            "geometry": _rect_wgs84(lon, lat, 60, 48, 80, 60),
            "height_m": 18.0,
            "sensitivity": "residential",
        },
    ]
    normal = solve_sunlight_and_fire(
        buildings=bldgs,
        standard_day="dahan",
        is_old_city_renewal=False,
        check_fire_rescue_pad=False,
    )
    old_city = solve_sunlight_and_fire(
        buildings=bldgs,
        standard_day="dahan",
        is_old_city_renewal=True,
        check_fire_rescue_pad=False,
    )

    assert normal["old_city_relaxation_applied"] is False
    assert old_city["old_city_relaxation_applied"] is True
    assert old_city["required_hours"] == pytest.approx(1.0)

    for res, expected_res_req in ((normal, 2.0), (old_city, 1.0)):
        by_id = {r["building_id"]: r for r in res["sunlight"]["buildings"]}
        kg = by_id["onsite_kindergarten"]
        rs = by_id["onsite_res_clear"]

        assert kg["standard_day_evaluated"] == "dongzhi"
        assert kg["required_hours"] == pytest.approx(3.0)
        assert kg["sunshine_hours"] < 3.0
        assert kg["status"] == "blocked"

        assert rs["standard_day_evaluated"] == "dahan"
        assert rs["required_hours"] == pytest.approx(expected_res_req)
        assert rs["status"] == "ok"

        assert res["sunlight"]["status"] == "blocked"
        assert res["status"] == "blocked"


# ── 3. GB 50016 §7.2 High-Rise Fire Rescue Staging Pad & Podium-Tower Separation ──

def test_fire_rescue_pad_pass_tight_parcel_and_podium_protrusion_fail():
    lon, lat = BEIJING
    # 1. Spacious parcel + 60m tower (>50m -> 20m x 10m) with 2.5m podium protrusion -> PASS
    pass_res = solve_sunlight_and_fire(
        buildings=[{
            "id": "tower_60m",
            "geometry": _rect_wgs84(lon, lat, -15, -10.5, 15, 10.5),
            "tower_geometry": _rect_wgs84(lon, lat, -12, -8, 12, 8),
            "podium_height_m": 12.0,
            "height_m": 60.0,
            "sensitivity": "commercial_exempt",
        }],
        parcel_boundary=_rect_wgs84(lon, lat, -40, -35, 40, 35),
    )
    pad_ok = pass_res["fire_rescue_pad"]
    assert pad_ok["status"] == "ok"
    assert pad_ok["applicable_highrise_count"] == 1
    assert pad_ok["passed_count"] == 1
    assert pad_ok["blocked_count"] == 0
    b_ok = pad_ok["buildings"][0]
    assert b_ok["required_length_m"] == pytest.approx(20.0)
    assert b_ok["required_width_m"] == pytest.approx(10.0)
    assert b_ok["podium_protrusion_m"] == pytest.approx(2.5, abs=0.15)
    assert len(pad_ok["pad_geojson"]["features"]) == 1
    assert any(
        f["properties"].get("layer") == "fire_rescue_pad"
        for f in pass_res["overlay_geojson"]["features"]
    )
    assert pass_res["status"] == "ok"

    # 2. Tight parcel (only 6m setback around 36m high-rise -> cannot fit 5m standoff + 10m width = 15m) -> BLOCKED
    tight_res = solve_sunlight_and_fire(
        buildings=[{
            "id": "tower_36m",
            "geometry": _rect_wgs84(lon, lat, -10, -8, 10, 8),
            "height_m": 36.0,
            "sensitivity": "commercial_exempt",
        }],
        parcel_boundary=_rect_wgs84(lon, lat, -16, -14, 16, 14),
    )
    assert tight_res["fire_rescue_pad"]["status"] == "blocked"
    assert tight_res["fire_rescue_pad"]["buildings"][0]["required_length_m"] == pytest.approx(15.0)
    assert tight_res["status"] == "blocked"

    # 3. Podium protrusion > 4.0m (6.0m on BOTH long edges) even inside giant parcel -> PODIUM_PROTRUSION_EXCEEDS_4M
    protrude_res = solve_sunlight_and_fire(
        buildings=[{
            "id": "tower_podium_wide",
            "geometry": _rect_wgs84(lon, lat, -16, -14, 16, 14),
            "tower_geometry": _rect_wgs84(lon, lat, -12, -8, 12, 8),
            "podium_height_m": 12.0,
            "height_m": 60.0,
            "sensitivity": "commercial_exempt",
        }],
        parcel_boundary=_rect_wgs84(lon, lat, -60, -60, 60, 60),
    )
    assert protrude_res["fire_rescue_pad"]["status"] == "blocked"
    assert protrude_res["fire_rescue_pad"]["buildings"][0]["reason_code"] == "PODIUM_PROTRUSION_EXCEEDS_4M"
    assert protrude_res["status"] == "blocked"

    # 4. Single 30m building WITHOUT parcel_boundary -> insufficient_data (non-blocking for L4 compat)
    no_parcel = solve_sunlight_and_fire(
        buildings=[{
            "id": "tower_no_parcel",
            "geometry": _rect_wgs84(lon, lat, -10, -8, 10, 8),
            "height_m": 30.0,
            "sensitivity": "residential",
        }],
    )
    assert no_parcel["fire_rescue_pad"]["status"] == "insufficient_data"
    assert no_parcel["status"] == "ok"

    # 5. Upper standoff bound (10.0m) succeeds when obstacles occupy 5.0..9.8m on both long sides
    ten_m_res = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "tower_36m_10m",
                "geometry": _rect_wgs84(lon, lat, -10, -8, 10, 8),
                "height_m": 36.0,
                "sensitivity": "commercial_exempt",
            },
            # Low kiosks blocking 5.0..9.8m standoff on both South (y=-17.8..-13.0) and North (y=13.0..17.8)
            # Wait: kept >= 9.0m away? Place at x=0..1, y=17.2..17.8 (distance 9.2m >= 9.0m high_to_multi ok!)
            # so d in (5.0, 6.5, 8.0, 9.5) all intersect y=17.2..17.8 (since 8 + 9.5 = 17.5 < 17.8!),
            # while d = 10.0 starts at y = 18.0 > 17.8 -> unobstructed!
            {
                "id": "kiosk_north",
                "geometry": _rect_wgs84(lon, lat, -1, 17.2, 1, 17.8),
                "height_m": 4.0,
                "sensitivity": "commercial_exempt",
            },
            {
                "id": "kiosk_south",
                "geometry": _rect_wgs84(lon, lat, -1, -17.8, 1, -17.2),
                "height_m": 4.0,
                "sensitivity": "commercial_exempt",
            },
        ],
        parcel_boundary=_rect_wgs84(lon, lat, -45, -45, 45, 45),
    )
    assert ten_m_res["fire_rescue_pad"]["status"] == "ok"
    assert ten_m_res["fire_rescue_pad"]["buildings"][0]["standoff_m"] == pytest.approx(10.0)


def test_podium_tower_differential_fire_separation():
    lon, lat = BEIJING
    # Building A: 12m podium (0..30) + recessed 60m tower (0..18)
    # Building B: 18m multi-story at x = 37..57 -> 7m from A podium (>=6m ok), 19m from A tower (>=9m ok)
    ok_res = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "b_a",
                "geometry": _rect_wgs84(lon, lat, 0, 0, 30, 20),
                "tower_geometry": _rect_wgs84(lon, lat, 0, 0, 18, 20),
                "podium_height_m": 12.0,
                "height_m": 60.0,
                "sensitivity": "commercial_exempt",
            },
            {
                "id": "b_b",
                "geometry": _rect_wgs84(lon, lat, 37, 0, 57, 20),
                "height_m": 18.0,
                "sensitivity": "commercial_exempt",
            },
        ],
        check_fire_rescue_pad=False,
    )
    assert ok_res["fire_separation"]["status"] == "ok"
    assert ok_res["fire_separation"]["violation_count"] == 0

    # Move B closer (x=35 -> 5m from 12m podium < 6m multi-to-multi!) -> BLOCKED with 6.0m requirement
    pod_fail = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "b_a",
                "geometry": _rect_wgs84(lon, lat, 0, 0, 30, 20),
                "tower_geometry": _rect_wgs84(lon, lat, 0, 0, 18, 20),
                "podium_height_m": 12.0,
                "height_m": 60.0,
                "sensitivity": "commercial_exempt",
            },
            {
                "id": "b_b",
                "geometry": _rect_wgs84(lon, lat, 35, 0, 55, 20),
                "height_m": 18.0,
                "sensitivity": "commercial_exempt",
            },
        ],
        check_fire_rescue_pad=False,
    )
    assert pod_fail["fire_separation"]["status"] == "blocked"
    v0 = pod_fail["fire_separation"]["violations"][0]
    assert v0["required_clearance_m"] == pytest.approx(6.0)
    assert v0["rule_tier"] == "multi_to_multi"

    # High-rise B (60m) at x=37 (7m from 12m podium < 9m high-to-multi, 19m from 60m tower >= 13m) -> BLOCKED (9.0m)
    hi_fail = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "b_a",
                "geometry": _rect_wgs84(lon, lat, 0, 0, 30, 20),
                "tower_geometry": _rect_wgs84(lon, lat, 0, 0, 18, 20),
                "podium_height_m": 12.0,
                "height_m": 60.0,
                "sensitivity": "commercial_exempt",
            },
            {
                "id": "b_b_hi",
                "geometry": _rect_wgs84(lon, lat, 37, 0, 57, 20),
                "height_m": 60.0,
                "sensitivity": "commercial_exempt",
            },
        ],
        check_fire_rescue_pad=False,
    )
    assert hi_fail["fire_separation"]["status"] == "blocked"
    v1 = hi_fail["fire_separation"]["violations"][0]
    assert v1["required_clearance_m"] == pytest.approx(9.0)
    assert v1["rule_tier"] == "high_to_multi"


def test_articulated_podium_tower_casts_less_shadow_than_unarticulated_slab():
    lon, lat = BEIJING
    podium_geom = _rect_wgs84(lon, lat, -35, 0, 35, 16)
    recessed_tower_geom = _rect_wgs84(lon, lat, -8, 4, 8, 12)
    north_res = {
        "id": "north_target",
        "geometry": _rect_wgs84(lon, lat, -12, 48, 12, 60),
        "height_m": 18.0,
        "sensitivity": "residential",
    }
    slab = solve_sunlight_and_fire(
        buildings=[
            {"id": "south_slab", "geometry": podium_geom, "height_m": 54.0, "sensitivity": "commercial_exempt"},
            north_res,
        ],
        standard_day="dahan",
        check_fire_rescue_pad=False,
    )
    articulated = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "south_art",
                "geometry": podium_geom,
                "tower_geometry": recessed_tower_geom,
                "podium_height_m": 10.0,
                "height_m": 54.0,
                "sensitivity": "commercial_exempt",
            },
            north_res,
        ],
        standard_day="dahan",
        check_fire_rescue_pad=False,
    )
    h_slab = slab["sunlight"]["buildings"][0]["sunshine_hours"]
    h_art = articulated["sunlight"]["buildings"][0]["sunshine_hours"]
    assert h_art > h_slab + 1.0, f"Expected articulated podium-tower ({h_art}h) > full slab ({h_slab}h)"


# ── 4. Dual-Track 3D Raytrace (Global Days, Southern Flip, Off-Site 3D, 2.5D vs 3D Compare) ──

def test_raytrace_3d_sydney_southern_flip_and_london_equinox():
    # Sydney southern hemisphere north-facade sampling & obstruction
    syd_lon, syd_lat = SYDNEY
    b_dummy = {"footprint_local_m": [[0, 0], [20, 0], [20, 10], [0, 10], [0, 0]], "podium_height_m": 9.0}
    pts_north_hem = _sample_south_facade_points_3d(b_dummy, site_lat_deg=35.0)
    pts_south_hem = _sample_south_facade_points_3d(b_dummy, site_lat_deg=-33.87)
    assert all(p[1] < 0.0 for p in pts_north_hem)
    assert all(p[1] > 10.0 for p in pts_south_hem)

    syd_blocked_ir = build_scene_ir_from_geometries(
        project_id="syd_3d",
        site_boundary_wgs84=_rect_wgs84(syd_lon, syd_lat, -80, -80, 80, 80),
        buildings=[
            {
                "building_id": "SYD_RES",
                "role": "proposed",
                "is_residential": True,
                "podium_floors": 3,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": _rect_wgs84(syd_lon, syd_lat, -12, 0, 12, 12),
            },
            {
                "building_id": "SYD_NORTH_TWR",
                "role": "proposed",
                "is_residential": False,
                "podium_floors": 16,
                "tower_floors": 0,
                "floor_height_m": 3.2,
                "geometry": _rect_wgs84(syd_lon, syd_lat, -40, 22, 40, 38),
            },
        ],
    )
    syd_clear_ir = build_scene_ir_from_geometries(
        project_id="syd_3d_clear",
        site_boundary_wgs84=_rect_wgs84(syd_lon, syd_lat, -80, -80, 80, 80),
        buildings=[
            {
                "building_id": "SYD_RES",
                "role": "proposed",
                "is_residential": True,
                "podium_floors": 3,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": _rect_wgs84(syd_lon, syd_lat, -12, 0, 12, 12),
            },
            {
                "building_id": "SYD_SOUTH_TWR",
                "role": "proposed",
                "is_residential": False,
                "podium_floors": 16,
                "tower_floors": 0,
                "floor_height_m": 3.2,
                "geometry": _rect_wgs84(syd_lon, syd_lat, -40, -32, 40, -16),
            },
        ],
    )
    syd_b = raytrace_scene_3d(syd_blocked_ir, standard_day="winter_solstice_south", step_minutes=15)
    syd_c = raytrace_scene_3d(syd_clear_ir, standard_day="winter_solstice_south", step_minutes=15)
    assert syd_b["hemisphere"] == "southern"
    assert syd_b["standard_day"] == "winter_solstice_south"
    h_blocked = next(r["sunshine_hours"] for r in syd_b["sunlight_3d"]["buildings"] if r["building_id"] == "SYD_RES")
    h_clear = next(r["sunshine_hours"] for r in syd_c["sunlight_3d"]["buildings"] if r["building_id"] == "SYD_RES")
    assert h_blocked < 2.0
    assert h_clear >= 5.0

    # London equinox 3D raytrace
    lon_lon, lon_lat = LONDON
    ldn_ir = build_scene_ir_from_geometries(
        project_id="ldn_3d",
        site_boundary_wgs84=_rect_wgs84(lon_lon, lon_lat, -60, -60, 60, 60),
        buildings=[{
            "building_id": "LDN_1",
            "role": "proposed",
            "podium_floors": 4,
            "tower_floors": 0,
            "floor_height_m": 3.0,
            "geometry": _rect_wgs84(lon_lon, lon_lat, -10, -10, 10, 10),
        }],
    )
    ldn = raytrace_scene_3d(ldn_ir, standard_day="equinox", step_minutes=15)
    assert ldn["hemisphere"] == "northern"
    assert ldn["standard_day"] == "equinox"
    assert ldn["noon_solar_altitude_deg"] == pytest.approx(90.0 - lon_lat, abs=0.3)


def test_raytrace_3d_offsite_sunlight_and_compare_25d_vs_3d():
    lon, lat = BEIJING
    geom_ex = _rect_wgs84(lon, lat, -12, 26, 12, 38)
    geom_prop = _rect_wgs84(lon, lat, -40, 0, 40, 16)

    # Track-1 (2.5D)
    res_25d = solve_sunlight_and_fire(
        buildings=[{
            "id": "PROP_TWR",
            "geometry": geom_prop,
            "height_m": 48.0,
            "sensitivity": "commercial_exempt",
        }],
        context_buildings=[{
            "id": "EX_NORTH",
            "geometry": geom_ex,
            "height_m": 15.0,
            "sensitivity": "residential",
            "use_verified": True,
        }],
        standard_day="dahan",
        required_hours=2.0,
        step_minutes=15,
    )

    # Track-2 (3D Trimesh)
    ir = build_scene_ir_from_geometries(
        project_id="dual_track",
        site_boundary_wgs84=_rect_wgs84(lon, lat, -80, -30, 80, 80),
        buildings=[
            {
                "building_id": "EX_NORTH",
                "role": "existing",
                "is_residential": True,
                "podium_floors": 5,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": geom_ex,
            },
            {
                "building_id": "PROP_TWR",
                "role": "proposed",
                "is_residential": False,
                "podium_floors": 15,
                "tower_floors": 0,
                "floor_height_m": 3.2,
                "geometry": geom_prop,
            },
        ],
    )
    res_3d = raytrace_scene_3d(ir, standard_day="dahan", required_hours=2.0, step_minutes=15)

    off3d = res_3d["offsite_sunlight_3d"]
    assert off3d["checked_count"] == 1
    assert off3d["status"] == "blocked"
    ex_row = off3d["buildings"][0]
    assert ex_row["building_id"] == "EX_NORTH"
    assert ex_row["baseline_hours"] >= 2.0
    assert ex_row["post_hours"] < 2.0
    assert ex_row["delta_hours"] < 0.0
    assert ex_row["violation_type"] == "NEWLY_SUBSTANDARD"
    # Proposed building is commercial_exempt -> sunlight_3d is not_applicable, overall blocked specifically for OFFSITE
    assert res_3d["sunlight_3d"]["buildings"] == []
    assert res_3d["sunlight_3d"]["status"] == "not_applicable"
    assert res_3d["status"] == "blocked"
    assert res_3d["reason_code"] == "OFFSITE_SUNLIGHT_3D_WORSENED"

    cmp_ok = compare_25d_vs_3d_sunlight(res_25d, res_3d)
    assert cmp_ok["matched_building_count"] == 1
    assert cmp_ok["verdict_agreement"] is True
    assert cmp_ok["max_abs_diff_hours"] <= 0.5
    assert cmp_ok["status"] == "ok"
    assert isinstance(cmp_ok["summary"], str) and len(cmp_ok["summary"]) > 0

    # Synthetic discrepancy check
    cmp_diff = compare_25d_vs_3d_sunlight(
        {"sunlight": {"buildings": [{"building_id": "B1", "sunshine_hours": 2.5, "status": "ok"}]}},
        {"sunlight_3d": {"buildings": [{"building_id": "B1", "sunshine_hours": 1.25, "status": "blocked"}]}},
    )
    assert cmp_diff["matched_building_count"] == 1
    assert cmp_diff["verdict_agreement"] is False
    assert cmp_diff["max_abs_diff_hours"] == pytest.approx(1.25)
    assert len(cmp_diff["discrepancies"]) == 1
    assert cmp_diff["status"] == "discrepancy"

    # Empty / unmatched -> strictly insufficient_data (never 0)
    cmp_empty = compare_25d_vs_3d_sunlight({"sunlight": {"buildings": []}}, {"sunlight_3d": {"buildings": []}})
    assert cmp_empty["status"] == "insufficient_data"
    assert cmp_empty["matched_building_count"] == 0
    assert cmp_empty["max_abs_diff_hours"] is None
    assert cmp_empty["verdict_agreement"] is None


def test_raytrace_3d_onsite_targets_unworsened_substandard_and_exempt_only():
    lon, lat = BEIJING
    # (a) Unworsened existing substandard neighbor + distant compliant proposed building -> overall OK (matches Track-1)
    unworsened_ir = build_scene_ir_from_geometries(
        project_id="dual_unworsened",
        site_boundary_wgs84=_rect_wgs84(lon, lat, -80, -30, 170, 170),
        buildings=[
            {
                "building_id": "EX_OLD_BLOCKER",
                "role": "existing",
                "is_residential": False,
                "podium_floors": 15,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": _rect_wgs84(lon, lat, -55, 0, 5, 16),
            },
            {
                "building_id": "EX_VICTIM",
                "role": "existing",
                "is_residential": True,
                "podium_floors": 5,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": _rect_wgs84(lon, lat, -12, 34, 12, 46),
            },
            {
                "building_id": "PROP_FAR",
                "role": "proposed",
                "is_residential": True,
                "podium_floors": 6,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": _rect_wgs84(lon, lat, 120, 120, 140, 135),
            },
        ],
    )
    res_unworsened = raytrace_scene_3d(unworsened_ir, standard_day="dahan", required_hours=2.0, step_minutes=15)
    assert [r["building_id"] for r in res_unworsened["sunlight_3d"]["buildings"]] == ["PROP_FAR"]
    assert res_unworsened["sunlight_3d"]["status"] == "ok"
    assert res_unworsened["offsite_sunlight_3d"]["status"] == "ok"
    v_row = next(r for r in res_unworsened["offsite_sunlight_3d"]["buildings"] if r["building_id"] == "EX_VICTIM")
    assert v_row["baseline_hours"] < 2.0
    assert v_row["post_hours"] == pytest.approx(v_row["baseline_hours"], abs=1e-4)
    assert v_row["violation_type"] is None
    assert res_unworsened["status"] == "ok"
    assert res_unworsened["reason_code"] == "OK"

    # (b) All-existing commercial-only scene -> never falls back to evaluating exempt malls
    exempt_only_ir = build_scene_ir_from_geometries(
        project_id="exempt_only",
        site_boundary_wgs84=_rect_wgs84(lon, lat, -60, -60, 60, 60),
        buildings=[{
            "building_id": "EX_MALL",
            "role": "existing",
            "is_residential": False,
            "podium_floors": 4,
            "tower_floors": 0,
            "floor_height_m": 4.0,
            "geometry": _rect_wgs84(lon, lat, -15, -10, 15, 10),
        }],
    )
    exempt_res = raytrace_scene_3d(exempt_only_ir, standard_day="dahan", step_minutes=15)
    assert exempt_res["sunlight_3d"]["buildings"] == []
    assert exempt_res["sunlight_3d"]["status"] == "not_applicable"
    assert exempt_res["status"] == "ok"


def test_harness_modeling_router_bodies_standard_day_validation():
    all_5_days = ("dahan", "dongzhi", "winter_solstice_north", "winter_solstice_south", "equinox")
    for d in all_5_days:
        assert Raytrace3DBody(project_id="p1", standard_day=d).standard_day == d

    with pytest.raises(ValidationError):
        Raytrace3DBody(project_id="p1", standard_day="summer_solstice_invalid")

    # DCC export / live sync bodies strictly enforce dahan/dongzhi to avoid silent wrong-physics sun exports
    for d in ("dahan", "dongzhi"):
        assert SketchUpExportBody(project_id="p1", standard_day=d).standard_day == d
        assert BlenderExportBody(project_id="p1", standard_day=d).standard_day == d
        assert BridgeSyncBody(project_id="p1", standard_day=d).standard_day == d

    for unsupported_dcc_day in ("winter_solstice_north", "winter_solstice_south", "equinox"):
        with pytest.raises(ValidationError):
            SketchUpExportBody(project_id="p1", standard_day=unsupported_dcc_day)
        with pytest.raises(ValidationError):
            BlenderExportBody(project_id="p1", standard_day=unsupported_dcc_day)
        with pytest.raises(ValidationError):
            BridgeSyncBody(project_id="p1", standard_day=unsupported_dcc_day)
