"""Offline engineering & HTTP integration tests for L4 Statutory Planning Solvers (/api/v1/harness-planning).

Covers:
  - Sunlight & Fire (`sunlight_fire.py`): GB 50180-2018 solar geometry latitude sensitivity
    (Beijing 39.9N vs Guangzhou 23.1N on dahan), real shadow obstruction vs adequate spacing,
    GB 50016-2014(2018) fire separation tiers (<6m, <9m, <13m) with conflict LineStrings, and fire lanes.
  - Three Lines & Land Use (`three_lines.py`): permanent farmland / ecological redline exact overlap m2,
    urban development boundary containment & exemptions, absent redline layer strictly `insufficient_data`,
    and GB_LANDUSE_CATALOG industrial-near-residential conflict detection.
  - District Fabric (`district_fabric.py`): multi-parcel weighted FAR/GFA, street-wall continuity ratio,
    3D view-corridor height intrusion blocking, vehicular parking calculation, and `population=None` -> `insufficient_data`.
  - Rural Village Planning (`rural_village.py`): 4 village categories (banqian_chebing blocks new homestead,
    tese_baohu 10m height cap), homestead cap / duplicate household, farmland balance deficit, compliant plan
    persisted in `harness-proposals.duckdb` with 0 writes to `workspace.duckdb`.
  - Real `create_app()` mounting for all `/api/v1/harness-planning/*` routes + `rules.yaml` compatibility.
"""
from __future__ import annotations

from hashlib import sha256
import json

from fastapi.testclient import TestClient
import pytest
from shapely.geometry import Point, box, mapping, shape

from desktop.backend import main as backend_main
from desktop.backend.harness_planning.district_fabric import solve_district_fabric
from desktop.backend.harness_planning.rural_village import RuralVillagePlanStore, solve_rural_village_plan
from desktop.backend.harness_planning.sunlight_fire import solve_sunlight_and_fire
from desktop.backend.harness_planning.three_lines import solve_three_lines_compliance
from desktop.backend.harness_r0 import scope as r0_scope, spatial
from desktop.backend.harness_sp2.rules_engine import load_rules_catalog
from src.core import runtime_adapter, spatial_engine_v2 as spatial_v2

PID = "l4_planning_site"
BJ_LON, BJ_LAT = 116.40, 39.90
GZ_LON, GZ_LAT = 113.26, 23.13
CD_LON, CD_LAT = 104.082, 30.669


def _rect_wgs84(lon0: float, lat0: float, x0: float, y0: float, x1: float, y1: float) -> dict:
    """Build a WGS-84 Polygon from local metric offsets (meters) around (lon0, lat0)."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    rect_m = box(origin_m.x + x0, origin_m.y + y0, origin_m.x + x1, origin_m.y + y1)
    return plane.output(rect_m)


def _point_wgs84(lon0: float, lat0: float, x: float, y: float) -> list[float]:
    """Convert local metric offset (meters) around (lon0, lat0) to [lon, lat]."""
    plane = spatial._plane("EPSG:4326", Point(lon0, lat0))
    origin_m = plane.project(Point(lon0, lat0))
    out = plane.output(Point(origin_m.x + x, origin_m.y + y))
    return [float(out["coordinates"][0]), float(out["coordinates"][1])]


def _max_north_extent_m(shadow_fc: dict, origin_lon: float, origin_lat: float, base_top_y: float) -> float:
    """Measure furthest northward shadow reach (meters) beyond a building's northern wall."""
    plane = spatial._plane("EPSG:4326", Point(origin_lon, origin_lat))
    origin_m = plane.project(Point(origin_lon, origin_lat))
    max_y = origin_m.y + base_top_y
    for feat in (shadow_fc or {}).get("features") or []:
        geom = feat.get("geometry")
        if not geom:
            continue
        pm = plane.project(shape(geom))
        if not pm.is_empty:
            max_y = max(max_y, pm.bounds[3])
    return max_y - (origin_m.y + base_top_y)


def _logical_workspace_sha256(db) -> str:
    h = sha256()
    tables = [
        str(r[0])
        for r in db.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name"
        ).fetchall()
    ]
    for tbl in tables:
        cols = [
            (str(r[0]), "GEOMETRY" if "GEOMETRY" in str(r[1]).upper() else str(r[1]))
            for r in db.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
                [tbl],
            ).fetchall()
        ]
        h.update(f"TABLE:{tbl}:{cols}\n".encode("utf-8"))
        exprs = [
            f"COALESCE(ST_AsWKB(\"{c}\")::VARCHAR, 'NULL')" if "GEOMETRY" in dt.upper()
            else f"COALESCE(CAST(\"{c}\" AS VARCHAR), 'NULL')"
            for c, dt in cols
        ]
        if exprs:
            rows = db.execute(f"SELECT {', '.join(exprs)} FROM main.\"{tbl}\"").fetchall()
            for row in sorted(tuple(str(v) for v in r) for r in rows):
                h.update((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
    return h.hexdigest()


# ── 1. Sunlight & Fire (GB 50180-2018 & GB 50016-2014(2018)) ──

def test_sunlight_solar_geometry_latitude_ratio_beijing_vs_guangzhou():
    bj_res = solve_sunlight_and_fire(
        buildings=[{
            "id": "b_bj",
            "name": "北京测试塔楼",
            "geometry": _rect_wgs84(BJ_LON, BJ_LAT, -10, -10, 10, 10),
            "height_m": 30.0,
            "is_residential": True,
        }],
        standard_day="dahan",
    )
    gz_res = solve_sunlight_and_fire(
        buildings=[{
            "id": "b_gz",
            "name": "广州测试塔楼",
            "geometry": _rect_wgs84(GZ_LON, GZ_LAT, -10, -10, 10, 10),
            "height_m": 30.0,
            "is_residential": True,
        }],
        standard_day="dahan",
    )
    assert bj_res["site_latitude_deg"] == pytest.approx(BJ_LAT, abs=0.05)
    assert gz_res["site_latitude_deg"] == pytest.approx(GZ_LAT, abs=0.05)
    # On 大寒日 (declination ~ -20.1 deg), Beijing solar altitude (~30 deg) < Guangzhou (~46.8 deg)
    assert bj_res["noon_solar_altitude_deg"] < gz_res["noon_solar_altitude_deg"]
    assert bj_res["noon_shadow_factor"] > gz_res["noon_shadow_factor"]
    # Real shadow geometry must extend strictly further north in Beijing than Guangzhou!
    bj_reach = _max_north_extent_m(bj_res["sunlight"]["shadow_geojson"], BJ_LON, BJ_LAT, 10.0)
    gz_reach = _max_north_extent_m(gz_res["sunlight"]["shadow_geojson"], GZ_LON, GZ_LAT, 10.0)
    assert bj_reach > gz_reach * 1.4, f"Expected Beijing shadow reach > 1.4x Guangzhou, got BJ={bj_reach:.1f}m GZ={gz_reach:.1f}m"

    # Winter solstice (dongzhi, ~ -23.44 deg) yields lower noon altitude than dahan at same latitude
    bj_dz = solve_sunlight_and_fire(
        buildings=[{
            "id": "b_bj",
            "geometry": _rect_wgs84(BJ_LON, BJ_LAT, -10, -10, 10, 10),
            "height_m": 30.0,
            "is_residential": True,
        }],
        standard_day="dongzhi",
    )
    assert bj_dz["noon_solar_altitude_deg"] < bj_res["noon_solar_altitude_deg"]
    assert bj_dz["noon_shadow_factor"] > bj_res["noon_shadow_factor"]


def test_sunlight_tall_south_blocker_vs_sufficient_spacing():
    # Blocked case: 45m tall wide south tower only 10m south of 18m north residential building in Beijing
    blocked = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "south_tower",
                "name": "南侧高层",
                "geometry": _rect_wgs84(BJ_LON, BJ_LAT, -40, 0, 40, 16),
                "height_m": 45.0,
                "is_residential": False,
            },
            {
                "id": "north_res",
                "name": "北侧住宅",
                "geometry": _rect_wgs84(BJ_LON, BJ_LAT, -12, 26, 12, 38),
                "height_m": 18.0,
                "is_residential": True,
            },
        ],
        standard_day="dahan",
        required_hours=2.0,
        step_minutes=15,
    )
    assert blocked["sunlight"]["status"] == "blocked"
    assert blocked["status"] == "blocked"
    north_b = next(b for b in blocked["sunlight"]["buildings"] if b["building_id"] == "north_res")
    assert north_b["sunshine_hours"] < 2.0
    assert north_b["status"] == "blocked"
    assert north_b["dominant_blocker_id"] == "south_tower"
    assert len(blocked["sunlight"]["shadow_geojson"]["features"]) >= 1

    # Passing case: move north residential building 140m north (well beyond 45m * 1.73 shadow reach)
    ok = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "south_tower",
                "name": "南侧高层",
                "geometry": _rect_wgs84(BJ_LON, BJ_LAT, -40, 0, 40, 16),
                "height_m": 45.0,
                "is_residential": False,
            },
            {
                "id": "north_res",
                "name": "北侧住宅",
                "geometry": _rect_wgs84(BJ_LON, BJ_LAT, -12, 156, 12, 168),
                "height_m": 18.0,
                "is_residential": True,
            },
        ],
        standard_day="dahan",
        required_hours=2.0,
        step_minutes=15,
        parcel_boundary=_rect_wgs84(BJ_LON, BJ_LAT, -80, -25, 80, 195),
        fire_lane_width_m=4.5,
    )
    assert ok["sunlight"]["status"] == "ok"
    north_ok = next(b for b in ok["sunlight"]["buildings"] if b["building_id"] == "north_res")
    assert north_ok["sunshine_hours"] >= 2.0
    assert north_ok["status"] == "ok"
    assert ok["fire_separation"]["status"] == "ok"
    assert ok["fire_lane"]["status"] == "ok"
    assert ok["status"] == "ok"


@pytest.mark.parametrize(
    ("h_a", "h_b", "gap_m", "expected_status", "expected_req_m", "expected_pad_m"),
    [
        (18.0, 18.0, 5.0, "blocked", 6.0, 12),
        (18.0, 18.0, 6.5, "ok", 6.0, 12),
        (30.0, 18.0, 8.0, "blocked", 9.0, 15),
        (30.0, 18.0, 9.5, "ok", 9.0, 15),
        (30.0, 30.0, 12.0, "blocked", 13.0, 15),
        (30.0, 30.0, 13.5, "ok", 13.0, 15),
    ],
)
def test_fire_separation_tiers_and_conflict_linestrings(h_a, h_b, gap_m, expected_status, expected_req_m, expected_pad_m):
    res = solve_sunlight_and_fire(
        buildings=[
            {
                "id": "b_a",
                "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 20, 20),
                "height_m": h_a,
                "is_residential": False,
            },
            {
                "id": "b_b",
                "geometry": _rect_wgs84(CD_LON, CD_LAT, 20 + gap_m, 0, 40 + gap_m, 20),
                "height_m": h_b,
                "is_residential": False,
            },
        ],
        parcel_boundary=_rect_wgs84(CD_LON, CD_LAT, -20, -20, 65 + gap_m, 40),
        fire_lane_width_m=4.2,
    )
    fs = res["fire_separation"]
    assert fs["status"] == expected_status
    assert res["fire_lane"]["turning_pad_required_m"] == expected_pad_m
    if expected_status == "blocked":
        assert fs["violation_count"] == 1
        v = fs["violations"][0]
        assert v["required_clearance_m"] == pytest.approx(expected_req_m, abs=0.05)
        assert v["actual_clearance_m"] == pytest.approx(gap_m, abs=0.25)
        assert v["deficit_m"] == pytest.approx(expected_req_m - gap_m, abs=0.25)
        feats = fs["conflict_geojson"]["features"]
        assert len(feats) == 1
        assert feats[0]["geometry"]["type"] == "LineString"
    else:
        assert fs["violation_count"] == 0
        assert len(fs["conflict_geojson"]["features"]) == 0


def test_fire_lane_narrow_width_blocks():
    res = solve_sunlight_and_fire(
        buildings=[{
            "id": "b1",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 20, 20),
            "height_m": 28.0,
            "is_residential": False,
        }],
        parcel_boundary=_rect_wgs84(CD_LON, CD_LAT, -2, -2, 22, 22),
        fire_lane_width_m=3.2,
    )
    assert res["fire_lane"]["status"] == "blocked"
    assert res["fire_lane"]["required_width_m"] == 4.0
    assert res["fire_lane"]["turning_pad_required_m"] == 15
    assert res["status"] == "blocked"


# ── 2. Three Lines & Land Use Compliance ──

def test_three_lines_absent_layers_are_strictly_insufficient_data():
    res = solve_three_lines_compliance(
        parcels=[{
            "parcel_id": "p1",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60),
            "landuse_code": "R2",
        }],
        redline_layers={},
    )
    assert res["status"] == "insufficient_data"
    assert res["checks"]["permanent_farmland"]["status"] == "insufficient_data"
    assert res["checks"]["ecological_redline"]["status"] == "insufficient_data"
    assert res["checks"]["urban_development_boundary"]["status"] == "insufficient_data"

    # Supplying only permanent_farmland (clean) must NOT turn overall status into "ok"
    partial = solve_three_lines_compliance(
        parcels=[{
            "parcel_id": "p1",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60),
            "landuse_code": "R2",
        }],
        redline_layers={"permanent_farmland": _rect_wgs84(CD_LON, CD_LAT, 200, 200, 300, 300)},
    )
    assert partial["checks"]["permanent_farmland"]["status"] == "ok"
    assert partial["checks"]["ecological_redline"]["status"] == "insufficient_data"
    assert partial["checks"]["urban_development_boundary"]["status"] == "insufficient_data"
    assert partial["status"] == "insufficient_data"


def test_three_lines_redline_encroachments_and_udb_exemption():
    parcel = _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100)
    # 20m x 20m = 400 m2 permanent farmland overlap; 10m x 30m = 300 m2 ecological redline overlap
    pf = _rect_wgs84(CD_LON, CD_LAT, 80, 0, 120, 20)
    eco = _rect_wgs84(CD_LON, CD_LAT, 0, 90, 30, 120)
    udb = _rect_wgs84(CD_LON, CD_LAT, -50, -50, 90, 150)  # clips eastern 10m x 100m = 1000 m2 outside

    res = solve_three_lines_compliance(
        parcels=[{"parcel_id": "p1", "geometry": parcel, "landuse_code": "07"}],
        redline_layers={
            "permanent_farmland": pf,
            "ecological_redline": eco,
            "urban_development_boundary": udb,
        },
    )
    assert res["status"] == "blocked"
    assert res["checks"]["permanent_farmland"]["status"] == "blocked"
    assert res["checks"]["permanent_farmland"]["overlap_area_m2"] == pytest.approx(400.0, rel=0.05)
    assert res["checks"]["ecological_redline"]["status"] == "blocked"
    assert res["checks"]["ecological_redline"]["overlap_area_m2"] == pytest.approx(300.0, rel=0.05)
    assert res["checks"]["urban_development_boundary"]["status"] == "blocked"
    assert res["checks"]["urban_development_boundary"]["outside_area_m2"] == pytest.approx(1000.0, rel=0.05)

    # Outside UDB with explicit rural_village exemption must NOT block UDB check
    exempt_res = solve_three_lines_compliance(
        parcels=[{
            "parcel_id": "p_rural",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 150, 150, 200, 200),
            "landuse_code": "0703",
            "exemption": "rural_village",
        }],
        redline_layers={
            "permanent_farmland": pf,
            "ecological_redline": eco,
            "urban_development_boundary": udb,
        },
    )
    assert exempt_res["checks"]["urban_development_boundary"]["exempt"] is True
    assert exempt_res["checks"]["urban_development_boundary"]["status"] == "ok"
    assert exempt_res["status"] == "ok"


def test_three_lines_gb_landuse_industrial_next_to_residential_conflict():
    udb = _rect_wgs84(CD_LON, CD_LAT, -100, -100, 300, 300)
    far_away = _rect_wgs84(CD_LON, CD_LAT, 500, 500, 550, 550)
    conflict = solve_three_lines_compliance(
        parcels=[
            {"parcel_id": "p_res", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60), "landuse_code": "R2"},
        ],
        surrounding_landuse=[
            {"parcel_id": "p_ind", "geometry": _rect_wgs84(CD_LON, CD_LAT, 70, 0, 130, 60), "landuse_code": "1002"},
        ],
        redline_layers={
            "permanent_farmland": far_away,
            "ecological_redline": far_away,
            "urban_development_boundary": udb,
        },
    )
    assert conflict["landuse_compatibility"]["conflict_count"] >= 1
    assert conflict["status"] == "blocked"
    assert "R2" in conflict["landuse_compatibility"]["catalog_codes"]

    clean = solve_three_lines_compliance(
        parcels=[
            {"parcel_id": "p_res", "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 60, 60), "landuse_code": "R2"},
        ],
        surrounding_landuse=[
            {"parcel_id": "p_park", "geometry": _rect_wgs84(CD_LON, CD_LAT, 65, 0, 120, 60), "landuse_code": "G1"},
        ],
        redline_layers={
            "permanent_farmland": far_away,
            "ecological_redline": far_away,
            "urban_development_boundary": udb,
        },
    )
    assert clean["landuse_compatibility"]["conflict_count"] == 0
    assert clean["status"] == "ok"


# ── 3. Multi-Parcel District Urban Design Fabric & Capacity ──

def test_district_fabric_weighted_far_street_wall_view_corridor_parking_and_population_honesty():
    p1 = _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100)       # 10,000 m2
    p2 = _rect_wgs84(CD_LON, CD_LAT, 110, 0, 310, 100)     # 20,000 m2
    # Road along y = -4 from x=0..100 (100m total frontage); building facade at y=2..14 (within 3-15m from road!)
    road_line = {
        "type": "LineString",
        "coordinates": [
            _point_wgs84(CD_LON, CD_LAT, 0, -4),
            _point_wgs84(CD_LON, CD_LAT, 100, -4),
        ],
    }
    bldg_street = _rect_wgs84(CD_LON, CD_LAT, 0, 2, 60, 14)  # 60m occupied along the 100m road
    # 3D view corridor: viewpoint (0, 200, eye_h=10m) -> landmark (200, 200, target_h=50m); midpoint allowed height = 30m
    vp = _point_wgs84(CD_LON, CD_LAT, 0, 200) + [10.0]
    lm = _point_wgs84(CD_LON, CD_LAT, 200, 200) + [50.0]
    bldg_intrude = _rect_wgs84(CD_LON, CD_LAT, 90, 190, 110, 210)

    res_blocked = solve_district_fabric(
        parcels=[
            {"parcel_id": "p1", "geometry": p1, "landuse_code": "R2", "far": 1.0, "footprint_m2": 2500.0},
            {"parcel_id": "p2", "geometry": p2, "landuse_code": "B1B2", "far": 2.5, "footprint_m2": 8000.0},
        ],
        buildings=[
            {"id": "b_wall", "geometry": bldg_street, "height_m": 16.0},
            {"id": "b_blocker", "geometry": bldg_intrude, "height_m": 42.0},
        ],
        roads=[road_line],
        view_corridor={"viewpoint": vp, "landmark": lm, "corridor_width_m": 30.0},
        population=None,
        proposed_parking_spaces=100,
    )
    sm = res_blocked["summary"]
    assert sm["parcel_count"] == 2
    assert sm["total_site_area_m2"] == pytest.approx(30000.0, rel=0.02)
    assert sm["total_gfa_m2"] == pytest.approx(60000.0, rel=0.02)
    assert sm["weighted_far"] == pytest.approx(2.0, abs=0.05)

    sw = res_blocked["street_wall"]
    assert sw["continuity_ratio"] == pytest.approx(0.6, abs=0.08)

    vc = res_blocked["view_corridor"]
    assert vc["status"] == "blocked"
    assert vc["intrusion_count"] == 1
    assert vc["max_intrusion_m"] == pytest.approx(12.0, abs=2.0)
    assert res_blocked["status"] == "blocked"

    tr = res_blocked["transport"]
    assert tr["spaces_required"] > 100
    assert tr["parking_deficit"] > 0

    # population=None MUST stay strictly insufficient_data (never ok!)
    assert res_blocked["public_facilities"]["status"] == "insufficient_data"

    # Lowering the midpoint building below sightline (22m < 30m) clears the corridor
    res_ok = solve_district_fabric(
        parcels=[
            {"parcel_id": "p1", "geometry": p1, "landuse_code": "R2", "far": 1.0, "footprint_m2": 2500.0},
        ],
        buildings=[
            {"id": "b_wall", "geometry": bldg_street, "height_m": 16.0},
            {"id": "b_low", "geometry": bldg_intrude, "height_m": 22.0},
        ],
        roads=[road_line],
        view_corridor={"viewpoint": vp, "landmark": lm, "corridor_width_m": 30.0},
        population=None,
    )
    assert res_ok["view_corridor"]["status"] == "ok"
    assert res_ok["view_corridor"]["intrusion_count"] == 0
    assert res_ok["public_facilities"]["status"] == "insufficient_data"
    assert res_ok["public_facilities"]["population"] is None
    assert res_ok["sub_statuses"]["public_facilities"] == "insufficient_data"
    assert res_ok["status"] == "ok"


# ── 4. Rural Village Planning (多规合一实用性村庄规划) ──

def test_rural_village_four_categories_homestead_and_farmland_balance(tmp_path):
    vb = _rect_wgs84(CD_LON, CD_LAT, 0, 0, 200, 200)

    # 1. 搬迁撤并类 blocks new permanent homestead expansion
    banqian = solve_rural_village_plan(
        village_name="示例撤并村",
        village_category="banqian_chebing",
        village_boundary=vb,
        homesteads=[{
            "homestead_id": "h1", "household_id": "hh_1",
            "footprint_m2": 120.0, "floors": 2, "height_m": 7.0, "is_new": True,
        }],
        occupied_farmland_m2=0.0,
        supplemented_farmland_m2=0.0,
    )
    assert banqian["status"] == "blocked"
    assert banqian["homestead_check"]["status"] == "blocked"

    # 2. 特色保护类 enforces <= 10m height cap
    tese = solve_rural_village_plan(
        village_name="川西林盘古村",
        village_category="tese_baohu",
        village_boundary=vb,
        homesteads=[{
            "homestead_id": "h1", "household_id": "hh_1",
            "footprint_m2": 130.0, "floors": 3, "height_m": 11.8, "is_new": False,
        }],
        heritage_preserved=True,
        occupied_farmland_m2=0.0,
        supplemented_farmland_m2=0.0,
    )
    assert tese["status"] == "blocked"
    assert tese["homestead_check"]["max_height_m"] <= 10.0

    # 3. Homestead > cap (200 > 160 m2) and duplicate household (一户一宅) -> blocked
    cap_bad = solve_rural_village_plan(
        village_name="集聚新村",
        village_category="jiju_tisheng",
        village_boundary=vb,
        homesteads=[
            {"homestead_id": "h1", "household_id": "hh_dup", "footprint_m2": 200.0, "floors": 2, "height_m": 7.5},
            {"homestead_id": "h2", "household_id": "hh_dup", "footprint_m2": 120.0, "floors": 2, "height_m": 7.5},
        ],
        homestead_cap_m2=160.0,
        occupied_farmland_m2=0.0,
        supplemented_farmland_m2=0.0,
    )
    assert cap_bad["status"] == "blocked"
    assert cap_bad["homestead_check"]["duplicate_households"]

    # 4. Farmland balance deficit (supplemented < occupied) -> blocked
    deficit = solve_rural_village_plan(
        village_name="占补失衡村",
        village_category="chengjiao_ronghe",
        village_boundary=vb,
        homesteads=[{"homestead_id": "h1", "household_id": "hh_1", "footprint_m2": 140.0, "floors": 2, "height_m": 8.0}],
        occupied_farmland_m2=1000.0,
        supplemented_farmland_m2=600.0,
    )
    assert deficit["status"] == "blocked"
    assert deficit["farmland_balance"]["status"] == "blocked"
    assert deficit["farmland_balance"]["net_balance_m2"] == pytest.approx(-400.0, abs=0.1)

    # 5. Compliant & balanced village plan -> ok and persisted in harness-proposals.duckdb!
    store = RuralVillagePlanStore(tmp_path, PID)
    good = solve_rural_village_plan(
        village_name="合规示范村",
        village_category="jiju_tisheng",
        village_boundary=vb,
        homesteads=[{
            "homestead_id": "h1", "household_id": "hh_1",
            "geometry": _rect_wgs84(CD_LON, CD_LAT, 20, 20, 32, 32),  # 144 m2 <= 160 m2
            "floors": 2, "height_m": 7.6, "is_new": True,
        }],
        homestead_cap_m2=160.0,
        occupied_farmland_m2=500.0,
        supplemented_farmland_m2=550.0,
        occupied_permanent_farmland_m2=0.0,
        facilities_checklist={
            "village_clinic": True,
            "elderly_daycare": True,
            "cultural_square": True,
            "sewage_treatment": True,
            "waste_sorting_station": True,
            "drinking_water_safe": True,
        },
    )
    assert good["status"] == "ok", good["violations"]
    assert good["farmland_balance"]["net_balance_m2"] == pytest.approx(50.0, abs=0.1)
    assert good["facilities_checklist"]["status"] == "ok"
    saved = store.save_plan(request_payload={"village_name": "合规示范村"}, result=good, register_tree=True)
    assert saved["plan_id"]
    assert saved["tree_node_id"]
    assert (tmp_path / "harness-proposals.duckdb").is_file()
    assert not (tmp_path / "workspace.duckdb").exists()
    plans = store.list_plans()
    assert len(plans) == 1
    assert plans[0]["plan_id"] == saved["plan_id"]
    assert plans[0]["village_name"] == "合规示范村"


# ── 5. Real create_app() HTTP Integration & rules.yaml Compatibility ──

def test_rules_yaml_retains_existing_10_rules_and_appends_5_l4_rules():
    cat = load_rules_catalog()
    assert cat["ruleset_rev"] == "sp2-rules.v1"
    ids = {r["rule_id"] for r in cat["rules"]}
    expected_legacy = {
        "R_PLAN_FAR", "R_PLAN_DENSITY", "R_PLAN_HEIGHT", "R_PLAN_GREEN", "R_PLAN_SETBACK",
        "R_RENEWAL_DEMO_20", "R_HERITAGE_LOCK", "R_WALK_15MIN", "R_UD_GUIDELINE_TDT1065",
        "R_SUNLIGHT_FIRE_STRUCT",
    }
    expected_l4 = {
        "R_GB50180_SUNLIGHT_HOURS", "R_GB50016_FIRE_SEPARATION", "R_THREE_LINES_REDLINE_OVERLAP",
        "R_RURAL_HOMESTEAD_CAP", "R_RURAL_FARMLAND_BALANCE",
    }
    assert expected_legacy <= ids
    assert expected_l4 <= ids


def test_harness_planning_routes_mounted_on_create_app_with_zero_workspace_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))

    # Patch runtime_adapter._ACTIVE_PROJECT_ID BEFORE engine.switch_project(PID) so monkeypatch
    # captures and restores the original active project ID (preventing cross-test 409 pollution)!
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)
    monkeypatch.setattr(backend_main, "_warmup_spatial_engine_bg", lambda: backend_main._spatial_warmup_done.set())

    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L4法定规划求解测试片区", city="成都", clone_default=False)
    engine.switch_project(PID)
    monkeypatch.setattr(spatial_v2, "_ENGINE_SINGLETON", engine)
    monkeypatch.setattr(spatial_v2, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)

    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L4边界', 960000.0, 104.080, 30.665, 104.090, 30.675, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675));
        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (101, '更新地块1', 10000.0, 104.0820, 30.6690, 104.0830, 30.6699, ST_MakeEnvelope(104.0820, 30.6690, 104.0830, 30.6699));
        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 5.0, 16.0, FALSE, 'normal', '', '', 400.0, 104.0821, 30.6691, 104.0824, 30.6693, ST_MakeEnvelope(104.0821, 30.6691, 104.0824, 30.6693));
        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'osm_1', '片区主街', 'primary', 1, '主干路', 200.0, 104.0815, 30.6690, 104.0840, 30.6690, ST_GeomFromText('LINESTRING(104.0815 30.6690, 104.0840 30.6690)'));
    """)
    db.execute("CHECKPOINT")
    ws_logical_before = _logical_workspace_sha256(db)
    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_raw_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)

    app = backend_main.create_app()
    try:
        with TestClient(app) as anon_client:
            unauth = anon_client.post("/api/v1/harness-planning/sunlight-fire", json={"project_id": PID})
            assert unauth.status_code in (401, 403)

        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            # Wait for async startup spatial warmup thread to finish before snapshotting raw workspace.duckdb
            backend_main._spatial_warmup_done.wait(10.0)
            assert _logical_workspace_sha256(engine._get_connection(PID)) == ws_logical_before
            engine._connections.pop(PID).close()
            ws_raw_before = sha256(ws_path.read_bytes()).hexdigest()
            engine._get_connection(PID)

            sf = client.post("/api/v1/harness-planning/sunlight-fire", json={
                "project_id": PID,
                "standard_day": "dahan",
                "include_workspace_buildings": True,
                "buildings": [{
                    "id": "prop_1",
                    "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 50, 20, 65),
                    "height_m": 18.0,
                    "is_residential": True,
                }],
            })
            assert sf.status_code == 200, sf.text
            assert sf.json()["analysis_crs"] and sf.json()["disclaimer"]

            tl = client.post("/api/v1/harness-planning/three-lines", json={
                "project_id": PID,
                "parcels": [{
                    "parcel_id": "p1",
                    "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 50, 50),
                    "landuse_code": "R2",
                }],
                "redline_layers": {},
            })
            assert tl.status_code == 200, tl.text
            assert tl.json()["status"] == "insufficient_data"

            df = client.post("/api/v1/harness-planning/district-fabric", json={
                "project_id": PID,
                "parcels": [{
                    "parcel_id": "p1",
                    "geometry": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 100, 100),
                    "landuse_code": "R2",
                    "far": 1.8,
                }],
                "population": None,
            })
            assert df.status_code == 200, df.text
            assert df.json()["public_facilities"]["status"] == "insufficient_data"

            rv = client.post("/api/v1/harness-planning/rural-village", json={
                "project_id": PID,
                "village_name": "HTTP合规测试村",
                "village_category": "jiju_tisheng",
                "village_boundary": _rect_wgs84(CD_LON, CD_LAT, 0, 0, 200, 200),
                "homesteads": [{
                    "homestead_id": "h1", "household_id": "hh_1",
                    "footprint_m2": 140.0, "floors": 2, "height_m": 7.5,
                }],
                "occupied_farmland_m2": 200.0,
                "supplemented_farmland_m2": 250.0,
                "persist": True,
            })
            assert rv.status_code == 200, rv.text
            assert rv.json()["status"] == "ok"
            plan_id = rv.json()["plan_id"]

            listed = client.get("/api/v1/harness-planning/rural-village/plans", params={"project_id": PID, "limit": 10})
            assert listed.status_code == 200, listed.text
            assert any(item["plan_id"] == plan_id for item in listed.json()["items"])

            # Verify BOTH logical & 0-byte raw workspace.duckdb immutability across all /harness-planning/* routes
            assert _logical_workspace_sha256(engine._get_connection(PID)) == ws_logical_before
            engine._connections.pop(PID).close()
            assert sha256(ws_path.read_bytes()).hexdigest() == ws_raw_before
            engine._get_connection(PID)
    finally:
        c = engine._connections.pop(PID, None)
        if c is not None:
            c.close()
