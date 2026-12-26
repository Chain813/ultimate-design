"""Strict TDD tests for L6-E Task 1B: Parametric Street Cross-Section (U-Section),
Continuous Streetscape Elevation & Skyline Compiler, and Isolated DuckDB Store.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import duckdb
import ezdxf
from PIL import Image
import pytest

from desktop.backend.harness_cartography.street_sections import (
    STREET_SECTION_REV,
    STREETSCAPE_ELEVATION_REV,
    StreetSectionStore,
    compile_street_cross_section,
    compile_streetscape_elevation,
    read_artifact_bytes,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_s6.compliance import GB45438_STANDARD, read_png_gb45438_metadata
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG, _db_path


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _sample_24m_collector_zones() -> list[dict]:
    """Symmetric 24.0m collector street cross-section."""
    return [
        {"kind": "sidewalk", "width_m": 3.0, "label": "西侧人行道"},
        {"kind": "amenity_tree", "width_m": 1.5, "label": "西侧树池带"},
        {"kind": "cycle_track", "width_m": 2.5, "label": "西侧非机动车道"},
        {"kind": "motor_lane", "width_m": 3.5, "label": "北向机动车道"},
        {"kind": "bus_lane", "width_m": 3.5, "label": "北向公交道"},
        {"kind": "median", "width_m": 1.5, "label": "中央绿化带"},
        {"kind": "motor_lane", "width_m": 3.5, "label": "南向机动车道"},
        {"kind": "cycle_track", "width_m": 2.0, "label": "东侧非机动车道"},
        {"kind": "sidewalk", "width_m": 3.0, "label": "东侧人行道"},
    ]  # 3 + 1.5 + 2.5 + 3.5 + 3.5 + 1.5 + 3.5 + 2.0 + 3.0 = 24.0


def _rect_poly_wgs84(lon0: float, lat0: float, lon1: float, lat1: float) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[
            [lon0, lat0],
            [lon1, lat0],
            [lon1, lat1],
            [lon0, lat1],
            [lon0, lat0],
        ]],
    }


def _svg_group_ids(svg_bytes: bytes) -> set[str]:
    root = ET.fromstring(svg_bytes.decode("utf-8"))
    ids: set[str] = set()
    for elem in root.iter():
        if elem.tag.endswith("}g") or elem.tag == "g":
            gid = elem.attrib.get("id")
            if gid:
                ids.add(gid)
    return ids


# ---------------------------------------------------------------------------
# Part 1: Parametric Street Cross-Section (U-Section)
# ---------------------------------------------------------------------------
def test_cross_section_width_mismatch_blocks_without_writing_artifacts(tmp_path: Path) -> None:
    zones = [
        {"kind": "sidewalk", "width_m": 3.0},
        {"kind": "motor_lane", "width_m": 3.5},
        {"kind": "motor_lane", "width_m": 3.5},
        {"kind": "sidewalk", "width_m": 2.5},
    ]  # sum = 12.5 vs redline = 14.0 -> delta = -1.5

    res = compile_street_cross_section(
        street_name="文庙前街",
        road_class="branch",
        redline_width_m=14.0,
        zones=zones,
        left_setback_m=3.0,
        right_setback_m=3.0,
        left_building_h_m=12.0,
        right_building_h_m=15.0,
        project_dir=tmp_path,
        project_id="proj_l6e_block",
        write_artifacts=True,
    )

    assert res["operator_rev"] == STREET_SECTION_REV
    assert res["status"] == "blocked"
    assert res["reason_code"] == "SECTION_WIDTH_MISMATCH"
    assert res["width_conserved"] is False
    assert res["redline_zone_sum_m"] == pytest.approx(12.5, abs=1e-4)
    assert res["width_delta_m"] == pytest.approx(-1.5, abs=1e-4)
    assert res["artifacts"] == {}
    assert res["persisted"] is False
    assert not (tmp_path / "harness_exports" / "cartography").exists()
    json.dumps(res, allow_nan=False)


def test_cross_section_outside_redline_frontage_and_chinese_road_class_aliases(tmp_path: Path) -> None:
    zones = [
        {"kind": "frontage", "width_m": 4.0, "outside_redline": True, "label": "西侧商业前区"},
        {"kind": "sidewalk", "width_m": 3.0},
        {"kind": "motor_lane", "width_m": 3.5},
        {"kind": "motor_lane", "width_m": 3.5},
        {"kind": "sidewalk", "width_m": 3.0},
        {"kind": "frontage", "width_m": 3.0, "in_redline": False, "label": "东侧退界前区"},
    ]  # redline sum = 13.0 exact

    for alias, canonical in (
        ("主干路", "arterial"),
        ("次干路", "collector"),
        ("支路", "branch"),
        ("步行街/巷", "pedestrian_alley"),
    ):
        res = compile_street_cross_section(
            street_name="春熙示范路",
            road_class=alias,
            redline_width_m=13.0,
            zones=zones,
            left_setback_m=4.0,
            right_setback_m=3.0,
            left_building_h_m=18.0,
            right_building_h_m=22.0,
            write_artifacts=False,
        )
        assert res["status"] == "ok"
        assert res["road_class"] == canonical
        assert res["redline_zone_sum_m"] == pytest.approx(13.0, abs=1e-4)
        assert res["total_corridor_width_m"] == pytest.approx(20.0, abs=1e-4)
        assert res["d_to_h_ratio"] == pytest.approx(1.0, abs=1e-3)
        assert res["enclosure_label"] == "宜人街谷"

    # outside_redline zone placed in the middle of redline zones must fail
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="非法前区位置",
            road_class="branch",
            redline_width_m=10.0,
            zones=[
                {"kind": "sidewalk", "width_m": 5.0},
                {"kind": "frontage", "width_m": 2.0, "outside_redline": True},
                {"kind": "sidewalk", "width_m": 5.0},
            ],
            write_artifacts=False,
        )


def test_cross_section_input_validation_rejects_invalid_types_and_ranges() -> None:
    valid_zones = [{"kind": "sidewalk", "width_m": 6.0}]

    # bool / NaN / Inf / <= 0 redline width
    for bad_w in (True, False, 0.0, -5.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            compile_street_cross_section(
                street_name="测试街",
                road_class="branch",
                redline_width_m=bad_w,  # type: ignore[arg-type]
                zones=valid_zones,
                write_artifacts=False,
            )

    # Empty zones, unknown road_class, unknown zone kind, zero/negative/bool zone width
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街", road_class="branch", redline_width_m=6.0, zones=[], write_artifacts=False
        )
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街", road_class="highway_99", redline_width_m=6.0, zones=valid_zones, write_artifacts=False
        )
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街",
            road_class="branch",
            redline_width_m=6.0,
            zones=[{"kind": "helipad", "width_m": 6.0}],
            write_artifacts=False,
        )
    for bad_zw in (0.0, -2.0, True, float("nan")):
        with pytest.raises(ValueError):
            compile_street_cross_section(
                street_name="测试街",
                road_class="branch",
                redline_width_m=6.0,
                zones=[{"kind": "sidewalk", "width_m": bad_zw}],
                write_artifacts=False,
            )

    # Negative setbacks / heights
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街",
            road_class="branch",
            redline_width_m=6.0,
            zones=valid_zones,
            left_setback_m=-1.0,
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街",
            road_class="branch",
            redline_width_m=6.0,
            zones=valid_zones,
            right_building_h_m=-3.0,
            write_artifacts=False,
        )

    # Underground pipes: unknown kind, negative depth, out-of-bounds offset
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街",
            road_class="branch",
            redline_width_m=6.0,
            zones=valid_zones,
            underground_pipes=[{"kind": "lava_pipe", "depth_m": 1.2, "offset_m": 2.0}],
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街",
            road_class="branch",
            redline_width_m=6.0,
            zones=valid_zones,
            underground_pipes=[{"kind": "water", "depth_m": -0.5, "offset_m": 2.0}],
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_street_cross_section(
            street_name="测试街",
            road_class="branch",
            redline_width_m=6.0,
            zones=valid_zones,
            left_setback_m=2.0,
            right_setback_m=2.0,
            underground_pipes=[{"kind": "water", "depth_m": 1.2, "offset_m": 8.5}],
            write_artifacts=False,
        )


def test_cross_section_cjj37_warnings_and_pipe_clearance_audit() -> None:
    zones = [
        {"kind": "sidewalk", "width_m": 1.2},      # < 2.0 -> NARROW_SIDEWALK_CJJ37
        {"kind": "cycle_track", "width_m": 1.5},   # < 2.0 -> NARROW_CYCLE_TRACK_CJJ37
        {"kind": "motor_lane", "width_m": 2.5},    # < 2.8 -> MOTOR_LANE_WIDTH_OUT_OF_RANGE_CJJ37
        {"kind": "bus_lane", "width_m": 3.0},      # < 3.25 -> BUS_LANE_WIDTH_OUT_OF_RANGE_CJJ37
        {"kind": "motor_lane", "width_m": 4.0},    # > 3.75 -> MOTOR_LANE_WIDTH_OUT_OF_RANGE_CJJ37
        {"kind": "sidewalk", "width_m": 2.8},      # < 3.0 when is_commercial_frontage=True
    ]  # sum = 15.0
    pipes = [
        {"kind": "water", "depth_m": 1.2, "offset_m": 2.0},
        {"kind": "power", "depth_m": 1.4, "offset_m": 2.3},     # dx=0.3 < 0.5 & dy=0.2 < 0.5 -> conflict!
        {"kind": "sewage", "depth_m": 2.6, "offset_m": 7.5},    # clear
    ]

    res = compile_street_cross_section(
        street_name="老城改造支路",
        road_class="branch",
        redline_width_m=15.0,
        zones=zones,
        is_commercial_frontage=True,
        underground_pipes=pipes,
        write_artifacts=False,
    )

    assert res["status"] == "ok"
    assert res["cjj37_compliant"] is False
    codes = set(res["warning_codes"])
    assert "NARROW_SIDEWALK_CJJ37" in codes
    assert "NARROW_CYCLE_TRACK_CJJ37" in codes
    assert "MOTOR_LANE_WIDTH_OUT_OF_RANGE_CJJ37" in codes
    assert "BUS_LANE_WIDTH_OUT_OF_RANGE_CJJ37" in codes
    assert "UNDERGROUND_PIPE_CLEARANCE_WARNING" in codes
    # Both sidewalks (1.2m and 2.8m commercial) flagged
    sidewalk_warns = [w for w in res["warnings"] if w["code"] == "NARROW_SIDEWALK_CJJ37"]
    assert len(sidewalk_warns) == 2


def test_cross_section_canyon_ratio_enclosure_bands_and_c3_honesty() -> None:
    base_zones = [{"kind": "sidewalk", "width_m": 3.0}, {"kind": "motor_lane", "width_m": 3.5}, {"kind": "motor_lane", "width_m": 3.5}, {"kind": "sidewalk", "width_m": 2.0}]  # 12m

    # C3 honesty: neither height provided -> d_to_h_ratio is None (NEVER invented!)
    res_none = compile_street_cross_section(
        street_name="无建筑高度街道",
        road_class="branch",
        redline_width_m=12.0,
        zones=base_zones,
        left_building_h_m=None,
        right_building_h_m=None,
        write_artifacts=False,
    )
    assert res_none["d_to_h_ratio"] is None
    assert res_none["mean_building_h_m"] is None
    assert res_none["enclosure_label"] == "未提供两侧建筑高度（待补录）"

    # All 4 spatial enclosure bands
    cases = [
        (24.0, 24.0, 0.5, "紧凑亲密"),     # D=12 / H=24 = 0.5 < 1.0
        (8.0, 12.0, 1.2, "宜人街谷"),      # D=12 / H=10 = 1.2 in [1.0, 2.0]
        (5.0, None, 2.4, "适度开敞"),      # D=12 / H=5 = 2.4 in (2.0, 3.0]
        (3.0, 3.0, 4.0, "开敞疏离"),       # D=12 / H=3 = 4.0 > 3.0
    ]
    for lh, rh, expected_ratio, expected_label in cases:
        res = compile_street_cross_section(
            street_name="街谷比例验证街",
            road_class="branch",
            redline_width_m=12.0,
            zones=base_zones,
            left_building_h_m=lh,
            right_building_h_m=rh,
            write_artifacts=False,
        )
        assert res["d_to_h_ratio"] == pytest.approx(expected_ratio, abs=1e-3)
        assert res["enclosure_label"] == expected_label


def test_cross_section_artifacts_svg_png_gb45438_dxf_roundtrip_and_json_serializable(tmp_path: Path) -> None:
    zones = _sample_24m_collector_zones()
    pipes = [
        {"kind": "power", "depth_m": 0.9, "offset_m": 1.8},
        {"kind": "telecom", "depth_m": 1.1, "offset_m": 3.5},
        {"kind": "water", "depth_m": 1.5, "offset_m": 6.0},
        {"kind": "stormwater", "depth_m": 2.2, "offset_m": 12.0},
        {"kind": "sewage", "depth_m": 2.8, "offset_m": 15.5},
        {"kind": "gas", "depth_m": 1.3, "offset_m": 19.0},
        {"kind": "utility_tunnel", "depth_m": 3.2, "offset_m": 22.0},
    ]

    res = compile_street_cross_section(
        street_name="人民中路次干道",
        road_class="collector",
        redline_width_m=24.0,
        zones=zones,
        left_setback_m=4.0,
        right_setback_m=4.0,
        left_building_h_m=18.0,
        right_building_h_m=22.0,
        underground_pipes=pipes,
        project_dir=tmp_path,
        project_id="proj_l6e_sec",
        design_id="sec_renmin_01",
        origin="ai",
        write_artifacts=True,
    )

    assert res["status"] == "ok"
    assert res["cjj37_compliant"] is True
    assert res["warning_codes"] == []
    assert res["d_to_h_ratio"] == pytest.approx(1.6, abs=1e-3)
    assert res["enclosure_label"] == "宜人街谷"
    assert res["persisted"] is True
    # 100% JSON serializable (no raw bytes, no NaN/Inf)
    encoded = json.dumps(res, allow_nan=False)
    assert len(encoded) > 100

    # 1. Verify SVG XML well-formedness, 6 semantic <g id="..."> layers, and GB 45438 <metadata>
    svg_bytes = read_artifact_bytes("sec_renmin_01", "svg", project_dir=tmp_path)
    svg_text = svg_bytes.decode("utf-8")
    root = ET.fromstring(svg_text)
    assert root.tag.endswith("svg")
    gids = _svg_group_ids(svg_bytes)
    expected_groups = {
        "section_buildings",
        "section_ground_zones",
        "section_street_furniture",
        "section_underground_pipes",
        "section_dimensions",
        "section_title_block",
    }
    assert expected_groups.issubset(gids), f"Missing SVG groups: {expected_groups - gids}"
    assert GB45438_STANDARD in svg_text
    assert "<metadata" in svg_text

    # 2. Verify 300 DPI PNG dimensions + GB 45438 metadata
    png_bytes = read_artifact_bytes("sec_renmin_01", "png", project_dir=tmp_path)
    with Image.open(BytesIO(png_bytes)) as img:
        assert img.format == "PNG"
        assert img.width >= 2400
        assert img.height >= 1200
    gb_meta = read_png_gb45438_metadata(png_bytes)
    assert gb_meta is not None
    assert gb_meta["standard"] == GB45438_STANDARD
    assert gb_meta["Label"] == "1"
    assert gb_meta["xmp_present"] is True

    # 3. Verify Metric 2D DXF roundtrip via ezdxf.read()
    dxf_bytes = read_artifact_bytes("sec_renmin_01", "dxf", project_dir=tmp_path)
    doc = ezdxf.read(StringIO(dxf_bytes.decode("utf-8")))
    assert doc.dxfversion == "AC1024"
    assert int(doc.header.get("$INSUNITS", 0)) == 6
    layer_names = {str(l.dxf.name) for l in doc.layers}
    expected_layers = {
        "01_REDLINE_BOUNDS",
        "02_GROUND_ZONES",
        "03_FLANKING_BUILDINGS",
        "04_UNDERGROUND_PIPES",
        "05_DIMENSIONS",
    }
    assert expected_layers.issubset(layer_names), f"Missing DXF layers: {expected_layers - layer_names}"
    assert len(list(doc.modelspace())) >= 15

    # 4. Also verify in-memory read_artifact_bytes when write_artifacts=False
    res_mem = compile_street_cross_section(
        street_name="内存预览街",
        road_class="branch",
        redline_width_m=12.0,
        zones=[
            {"kind": "sidewalk", "width_m": 2.5},
            {"kind": "motor_lane", "width_m": 3.5},
            {"kind": "motor_lane", "width_m": 3.5},
            {"kind": "sidewalk", "width_m": 2.5},
        ],
        origin="human",
        write_artifacts=False,
    )
    mem_png = read_artifact_bytes(res_mem["design_id"], "png")
    mem_meta = read_png_gb45438_metadata(mem_png)
    assert mem_meta is not None and mem_meta["Label"] == "0"
    assert len(read_artifact_bytes(res_mem["design_id"], "svg")) > 200
    assert len(read_artifact_bytes(res_mem["design_id"], "dxf")) > 200


# ---------------------------------------------------------------------------
# Part 2: Continuous Streetscape Elevation & Skyline Profile
# ---------------------------------------------------------------------------
def test_streetscape_elevation_projects_roles_roofs_skyline_and_locked_height_limit(tmp_path: Path) -> None:
    pid = "proj_l6e_elev"
    # Lock statutory max_height_m = 40.0m in L6-A conditions ledger
    ledger = PlanningConditionsLedgerStore(tmp_path, pid)
    ledger.lock_conditions(
        conditions={"max_height_m": 40.0, "landuse_code": "B1"},
        locked_by="chief_planner",
        note="历史风貌协调区限高40米",
    )

    # East-West road ~180m long near Chengdu (104.08E, 30.67N)
    # 0.001 deg lon ~ 95.8m at lat 30.67; 0.0001 deg lat ~ 11.1m
    road = {
        "type": "LineString",
        "coordinates": [[104.0800, 30.6700], [104.0820, 30.6700]],
    }
    buildings = [
        # North side, within 35m (lat 30.6701..30.67025 -> ~11m..28m north)
        {
            "building_id": "b_heritage",
            "name": "清代会馆",
            "role": "heritage_protected",
            "roof_type": "gable",
            "height_m": 12.0,
            "geometry": _rect_poly_wgs84(104.0801, 30.67010, 104.0804, 30.67022),
        },
        {
            "building_id": "b_existing",
            "name": "现状多层办公",
            "role": "existing",
            "roof_type": "hip",
            "height_m": 21.0,
            "geometry": _rect_poly_wgs84(104.0805, 30.67010, 104.0809, 30.67024),
        },
        {
            "building_id": "b_podium",
            "name": "拟建商业裙房",
            "role": "proposed_podium",
            "roof_type": "terrace",
            "height_m": 24.0,
            "geometry": _rect_poly_wgs84(104.0810, 30.67008, 104.0815, 30.67020),
        },
        {
            "building_id": "b_tower",
            "name": "拟建超高塔楼",
            "role": "proposed_tower",
            "roof_type": "flat",
            "height_m": 54.0,  # Breaches locked 40.0m!
            "geometry": _rect_poly_wgs84(104.0815, 30.67012, 104.0818, 30.67026),
        },
        # South side building (must be excluded for side="north")
        {
            "building_id": "b_south_excluded",
            "role": "existing",
            "roof_type": "flat",
            "height_m": 30.0,
            "geometry": _rect_poly_wgs84(104.0805, 30.66975, 104.0810, 30.66990),
        },
        # North side but > 35m away (~55m north -> excluded by corridor_depth_m=35.0)
        {
            "building_id": "b_far_north_excluded",
            "role": "existing",
            "roof_type": "flat",
            "height_m": 60.0,
            "geometry": _rect_poly_wgs84(104.0805, 30.67050, 104.0810, 30.67065),
        },
    ]

    # Pass looser caller locked_max_height_m=80.0 -> L6-A locked 40.0 MUST take precedence!
    res = compile_streetscape_elevation(
        street_name="宽窄东延段北侧立面",
        road_geometry=road,
        buildings=buildings,
        side="north",
        corridor_depth_m=35.0,
        locked_max_height_m=80.0,
        project_dir=tmp_path,
        project_id=pid,
        design_id="elev_kuanzhai_n01",
        origin="ai",
        write_artifacts=True,
    )

    assert res["operator_rev"] == STREETSCAPE_ELEVATION_REV
    assert res["status"] == "ok"
    assert res["locked_max_height_m"] == pytest.approx(40.0, abs=1e-4)
    assert res["height_limit_source"] == "locked_conditions_ledger"
    assert res["projected_building_count"] == 4
    assert res["corridor_length_m"] > 150.0
    assert res["max_facade_height_m"] == pytest.approx(54.0, abs=1e-3)
    assert res["min_facade_height_m"] == pytest.approx(12.0, abs=1e-3)
    assert res["mean_facade_height_m"] == pytest.approx(27.75, abs=1e-3)
    assert 0.5 < res["street_wall_continuity_ratio"] <= 1.0
    assert res["height_limit_breach_ids"] == ["b_tower"]
    assert len(res["skyline_profile"]) >= 6
    # Verify skyline stationing is monotonically non-decreasing
    s_vals = [pt["s_m"] for pt in res["skyline_profile"]]
    assert s_vals == sorted(s_vals)
    assert max(pt["h_m"] for pt in res["skyline_profile"]) == pytest.approx(54.0, abs=1e-3)

    # Overlay GeoJSON layers
    feats = res["overlay_geojson"]["features"]
    layers = [f["properties"]["layer"] for f in feats]
    assert layers.count("streetscape_corridor_axis") == 1
    assert layers.count("streetscape_facade_building") == 4
    b_ids_in_overlay = {
        f["properties"]["building_id"]
        for f in feats
        if f["properties"]["layer"] == "streetscape_facade_building"
    }
    assert b_ids_in_overlay == {"b_heritage", "b_existing", "b_podium", "b_tower"}

    # 100% JSON serializable
    json.dumps(res, allow_nan=False)

    # SVG layers & XML well-formedness
    svg_bytes = read_artifact_bytes("elev_kuanzhai_n01", "svg", project_dir=tmp_path)
    svg_text = svg_bytes.decode("utf-8")
    root = ET.fromstring(svg_text)
    assert root.tag.endswith("svg")
    gids = _svg_group_ids(svg_bytes)
    assert {
        "elevation_skyline",
        "elevation_facades",
        "elevation_height_limit",
        "elevation_axis",
    }.issubset(gids)
    assert GB45438_STANDARD in svg_text

    # 300 DPI PNG with GB 45438 metadata
    png_bytes = read_artifact_bytes("elev_kuanzhai_n01", "png", project_dir=tmp_path)
    with Image.open(BytesIO(png_bytes)) as img:
        assert img.format == "PNG"
        assert img.width >= 2400
    gb_meta = read_png_gb45438_metadata(png_bytes)
    assert gb_meta is not None
    assert gb_meta["standard"] == GB45438_STANDARD
    assert gb_meta["Label"] == "1"


def test_streetscape_elevation_c3_honesty_empty_corridor_and_missing_heights(tmp_path: Path) -> None:
    road = {"type": "LineString", "coordinates": [[104.0800, 30.6700], [104.0815, 30.6700]]}

    # 1. Zero buildings on north side (only south building exists)
    south_only = [
        {
            "building_id": "b_s1",
            "height_m": 18.0,
            "geometry": _rect_poly_wgs84(104.0802, 30.66975, 104.0806, 30.66990),
        }
    ]
    res_empty = compile_streetscape_elevation(
        street_name="北侧无建筑街段",
        road_geometry=road,
        buildings=south_only,
        side="north",
        project_dir=tmp_path,
        project_id="proj_c3",
        write_artifacts=True,
    )
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "NO_CORRIDOR_BUILDINGS"
    assert res_empty["max_facade_height_m"] is None
    assert res_empty["street_wall_continuity_ratio"] is None
    assert res_empty["artifacts"] == {}
    assert not (tmp_path / "harness_exports" / "cartography").exists()
    json.dumps(res_empty, allow_nan=False)

    # 2. North corridor buildings exist, but ALL lack numeric height_m and floors -> NEVER invent 10m!
    no_heights = [
        {
            "building_id": "b_no_h",
            "role": "existing",
            "geometry": _rect_poly_wgs84(104.0802, 30.67010, 104.0807, 30.67022),
        }
    ]
    res_no_h = compile_streetscape_elevation(
        street_name="缺失高度街段",
        road_geometry=road,
        buildings=no_heights,
        side="north",
        project_dir=tmp_path,
        project_id="proj_c3",
        write_artifacts=True,
    )
    assert res_no_h["status"] == "insufficient_data"
    assert res_no_h["reason_code"] == "MISSING_BUILDING_HEIGHTS"
    assert res_no_h["max_facade_height_m"] is None
    assert res_no_h["artifacts"] == {}

    # 3. Building with numeric `floors` (no `height_m`) derives height cleanly without inventing arbitrary default
    with_floors = [
        {
            "building_id": "b_floors",
            "floors": 5,
            "geometry": _rect_poly_wgs84(104.0802, 30.67010, 104.0807, 30.67022),
        }
    ]
    res_floors = compile_streetscape_elevation(
        street_name="按层数推算街段",
        road_geometry=road,
        buildings=with_floors,
        side="north",
        write_artifacts=False,
    )
    assert res_floors["status"] == "ok"
    assert res_floors["max_facade_height_m"] == pytest.approx(15.0, abs=1e-3)
    assert res_floors["buildings"][0]["height_source"] == "derived_from_floors"


def test_streetscape_elevation_validation_rejects_invalid_inputs() -> None:
    road = {"type": "LineString", "coordinates": [[104.0800, 30.6700], [104.0815, 30.6700]]}
    bldg = {
        "building_id": "b1",
        "height_m": 18.0,
        "geometry": _rect_poly_wgs84(104.0802, 30.67010, 104.0807, 30.67022),
    }

    with pytest.raises(ValueError):
        compile_streetscape_elevation(
            street_name="测试", road_geometry=road, buildings=[bldg], side="diagonal", write_artifacts=False
        )
    with pytest.raises(ValueError):
        compile_streetscape_elevation(
            street_name="测试", road_geometry=road, buildings=[bldg], corridor_depth_m=-5.0, write_artifacts=False
        )
    with pytest.raises(ValueError):
        compile_streetscape_elevation(
            street_name="测试",
            road_geometry=road,
            buildings=[{**bldg, "role": "alien_monolith"}],
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_streetscape_elevation(
            street_name="测试",
            road_geometry=road,
            buildings=[{**bldg, "roof_type": "onion_dome"}],
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_streetscape_elevation(
            street_name="测试",
            road_geometry={"type": "Point", "coordinates": [104.08, 30.67]},
            buildings=[bldg],
            write_artifacts=False,
        )


# ---------------------------------------------------------------------------
# Part 3: Isolated Read-Only-Safe DuckDB Store (StreetSectionStore)
# ---------------------------------------------------------------------------
def test_street_section_store_crud_409_400_corrupt_json_and_ro_immutability(tmp_path: Path) -> None:
    # Create a dummy workspace.duckdb to confirm 0-byte SHA-256 immutability
    ws_path = tmp_path / "workspace.duckdb"
    ws_path.write_bytes(b"immutable-workspace-sentinel")
    ws_sha_before = _file_sha256(ws_path)

    # 1. Read on non-existent DB/folder MUST NOT create folder or DB file
    missing_dir = tmp_path / "never_created_project"
    store_missing = StreetSectionStore(missing_dir, "proj_ro_check")
    assert store_missing.get_design("sec_none") is None
    assert store_missing.list_designs() == []
    assert store_missing.get_latest_design() is None
    assert not missing_dir.exists()

    # 2. Save cross_section & streetscape_elevation records
    proj_dir = tmp_path / "proj_store"
    store = StreetSectionStore(proj_dir, "proj_l6e_store")
    rec1 = store.save_design(
        design_id="sec_001",
        design_kind="cross_section",
        street_name="春熙路断面",
        request_payload={"redline_width_m": 24.0},
        result={"status": "ok", "reason_code": "OK", "d_to_h_ratio": 1.6},
        artifacts={"svg": {"rel_path": "harness_exports/cartography/sec_001.svg"}},
    )
    assert rec1["design_id"] == "sec_001"
    assert rec1["design_kind"] == "cross_section"

    rec2 = store.save_design(
        design_id="elev_001",
        design_kind="streetscape_elevation",
        street_name="春熙路北侧立面",
        request_payload={"side": "north"},
        result={"status": "ok", "reason_code": "OK", "max_facade_height_m": 42.0},
        artifacts={"png": {"rel_path": "harness_exports/cartography/elev_001.png"}},
    )
    assert rec2["design_id"] == "elev_001"

    # 3. Duplicate design_id -> 409 DUPLICATE_DESIGN_ID
    with pytest.raises(StoreError) as dup_exc:
        store.save_design(
            design_id="sec_001",
            design_kind="cross_section",
            street_name="重复ID",
            request_payload={},
            result={"status": "ok"},
        )
    assert dup_exc.value.status_code == 409
    assert dup_exc.value.code == "DUPLICATE_DESIGN_ID"

    # 4. Invalid limit -> 400 INVALID_LIMIT (bool, <= 0, float, NaN, fullwidth digits, non-digit str)
    for bad_limit in (True, False, 0, -3, 1.5, float("nan"), "１０", "-5", "10a", ""):
        with pytest.raises(StoreError) as lim_exc:
            store.list_designs(limit=bad_limit)  # type: ignore[arg-type]
        assert lim_exc.value.status_code == 400
        assert lim_exc.value.code == "INVALID_LIMIT"

    # Invalid design_kind -> 400
    with pytest.raises(StoreError) as kind_exc:
        store.list_designs(design_kind="invalid_kind")
    assert kind_exc.value.status_code == 400

    # 5. Read-only immutability: 0-byte SHA-256 unchanged across get/list/latest
    db_file = _db_path(proj_dir)
    sha_before = _file_sha256(db_file)

    got = store.get_design("sec_001")
    assert got is not None and got["street_name"] == "春熙路断面"
    assert got["result"]["d_to_h_ratio"] == 1.6

    all_items = store.list_designs(limit="10")  # ASCII digit string allowed
    assert len(all_items) == 2
    assert all_items[0]["design_id"] == "elev_001"  # latest first

    only_sec = store.list_designs(design_kind="cross_section")
    assert [r["design_id"] for r in only_sec] == ["sec_001"]

    latest_elev = store.get_latest_design(design_kind="streetscape_elevation")
    assert latest_elev is not None and latest_elev["design_id"] == "elev_001"

    assert _file_sha256(db_file) == sha_before

    # 6. Corrupt JSON resilience (must decode safely to {} without crashing)
    with duckdb.connect(str(db_file), config=_DB_CONFIG) as db:
        db.execute(
            """
            UPDATE street_section_designs
            SET request_json = '{bad_json', result_json = '[1,2,3]', artifacts_json = 'corrupt!'
            WHERE project_id = ? AND design_id = ?
            """,
            ["proj_l6e_store", "sec_001"],
        )
    corrupted = store.get_design("sec_001")
    assert corrupted is not None
    assert corrupted["request"] == {}
    assert corrupted["result"] == {}
    assert corrupted["artifacts"] == {}

    # 7. workspace.duckdb remains 0-byte SHA-256 unchanged
    assert _file_sha256(ws_path) == ws_sha_before


def test_streetscape_elevation_sides_featurecollection_partial_heights_and_ro_locked_lookup(tmp_path: Path) -> None:
    pid = "proj_l6e_sides"
    ledger = PlanningConditionsLedgerStore(tmp_path, pid)
    ledger.lock_conditions(conditions={"max_height_m": 25.0}, locked_by="reviewer")
    db_file = _db_path(tmp_path)
    db_sha_before = _file_sha256(db_file)

    # Reading StreetSectionStore when DB exists WITHOUT street_section_designs table -> 0-byte SHA-256 unchanged
    sec_store = StreetSectionStore(tmp_path, pid)
    assert sec_store.list_designs() == []
    assert sec_store.get_latest_design() is None
    assert sec_store.get_design("sec_missing") is None
    assert _file_sha256(db_file) == db_sha_before

    # Reversed East->West road + GeoJSON FeatureCollection with 1 valid + 1 missing height building
    road_ew_reversed = {
        "type": "LineString",
        "coordinates": [[104.0820, 30.6700], [104.0800, 30.6700]],
    }
    fc_buildings = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"building_id": "b_north_ok", "height_m": 30.0, "role": "proposed_tower", "roof_type": "flat"},
                "geometry": _rect_poly_wgs84(104.0804, 30.67010, 104.0810, 30.67022),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "b_north_missing_h", "role": "existing"},
                "geometry": _rect_poly_wgs84(104.0812, 30.67010, 104.0816, 30.67022),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "b_south_only", "height_m": 16.0, "role": "existing"},
                "geometry": _rect_poly_wgs84(104.0804, 30.66975, 104.0810, 30.66990),
            },
        ],
    }

    # side="north" on E->W road MUST still pick north buildings, and write_artifacts=False keeps DB 0-byte unchanged!
    res_n = compile_streetscape_elevation(
        street_name="反向东西路北侧",
        road_geometry=road_ew_reversed,
        buildings=fc_buildings,
        side="north",
        project_dir=tmp_path,
        project_id=pid,
        write_artifacts=False,
    )
    assert res_n["status"] == "ok"
    assert res_n["locked_max_height_m"] == pytest.approx(25.0, abs=1e-4)
    assert res_n["projected_building_count"] == 1
    assert res_n["buildings"][0]["building_id"] == "b_north_ok"
    assert res_n["missing_height_building_ids"] == ["b_north_missing_h"]
    assert res_n["height_limit_breach_ids"] == ["b_north_ok"]
    assert any(w["code"] == "PARTIAL_MISSING_BUILDING_HEIGHTS" for w in res_n["warnings"])
    assert res_n["persisted"] is False
    assert _file_sha256(db_file) == db_sha_before
    assert not (tmp_path / "harness_exports" / "cartography").exists()

    # On E->W road, side="left" is South!
    res_left = compile_streetscape_elevation(
        street_name="反向东西路左侧(南)",
        road_geometry=road_ew_reversed,
        buildings=fc_buildings,
        side="left",
        write_artifacts=False,
    )
    assert res_left["status"] == "ok"
    assert [b["building_id"] for b in res_left["buildings"]] == ["b_south_only"]

    # North-South road with side="east" and side="west"
    road_ns = {"type": "LineString", "coordinates": [[104.0800, 30.6700], [104.0800, 30.6716]]}
    ns_buildings = [
        {"building_id": "b_east", "height_m": 18.0, "geometry": _rect_poly_wgs84(104.08012, 30.6703, 104.08025, 30.6708)},
        {"building_id": "b_west", "height_m": 22.0, "geometry": _rect_poly_wgs84(104.07975, 30.6703, 104.07988, 30.6708)},
    ]
    res_e = compile_streetscape_elevation(
        street_name="南北路东侧", road_geometry=road_ns, buildings=ns_buildings, side="east", write_artifacts=False
    )
    assert [b["building_id"] for b in res_e["buildings"]] == ["b_east"]
    res_w = compile_streetscape_elevation(
        street_name="南北路西侧", road_geometry=road_ns, buildings=ns_buildings, side="west", write_artifacts=False
    )
    assert [b["building_id"] for b in res_w["buildings"]] == ["b_west"]


def test_cross_section_duplicate_design_id_409_does_not_clobber_disk_artifacts(tmp_path: Path) -> None:
    zones = [{"kind": "sidewalk", "width_m": 3.0}, {"kind": "motor_lane", "width_m": 3.5}, {"kind": "sidewalk", "width_m": 3.5}]
    first = compile_street_cross_section(
        street_name="首发支路",
        road_class="branch",
        redline_width_m=10.0,
        zones=zones,
        project_dir=tmp_path,
        project_id="proj_dup",
        design_id="sec_unique_01",
        write_artifacts=True,
    )
    assert first["persisted"] is True
    svg_path = Path(first["artifacts"]["svg"]["path"])
    sha_svg = _file_sha256(svg_path)

    with pytest.raises(StoreError) as exc:
        compile_street_cross_section(
            street_name="恶意覆盖支路",
            road_class="branch",
            redline_width_m=10.0,
            zones=zones,
            project_dir=tmp_path,
            project_id="proj_dup",
            design_id="sec_unique_01",
            write_artifacts=True,
        )
    assert exc.value.status_code == 409
    assert exc.value.code == "DUPLICATE_DESIGN_ID"
    assert _file_sha256(svg_path) == sha_svg

