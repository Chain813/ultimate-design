"""Strict TDD tests for L6-E Task 1A: Parcel-Level Statutory Control Unit Sheet Compiler
(`控规分地块法定图则卡`) and isolated read-only-safe `ControlUnitSheetStore`.
"""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import duckdb
import ezdxf
from PIL import Image
import pytest

from desktop.backend.harness_cartography import (
    CONTROL_UNIT_SHEET_REV,
    DXF_LAYER_NAMES,
    FACILITY_ICON_CODES,
    INTERSECTION_NO_ACCESS_M,
    MISSING_REGULATORY_LABEL,
    SCALE_LADDER,
    ControlUnitSheetStore,
    compile_control_unit_sheet,
    compile_control_unit_sheet_bundle,
    compute_access_controls,
)
from desktop.backend.harness_planning.conditions_ledger import PlanningConditionsLedgerStore
from desktop.backend.harness_s6.compliance import read_png_gb45438_metadata
from desktop.backend.harness_sp1.store import StoreError, _DB_CONFIG

# Helper: build a ~120m (E-W) x ~100m (N-S) corner parcel in Chengdu (CGCS2000 ~30.67N, 104.07E)
# At lat=30.67: 1 deg lat ≈ 110,865 m; 1 deg lon ≈ 95,785 m.
_LON0 = 104.0700
_LAT0 = 30.6700
_DLON_120M = 120.0 / 95785.0
_DLAT_100M = 100.0 / 110865.0
_DLON_15M = 15.0 / 95785.0
_DLAT_15M = 15.0 / 110865.0
_DLON_8M = 8.0 / 95785.0
_DLAT_40M = 40.0 / 110865.0
_DLON_40M = 40.0 / 95785.0


def _make_corner_parcel_geojson() -> dict:
    x0, y0 = _LON0, _LAT0
    x1, y1 = _LON0 + _DLON_120M, _LAT0 + _DLAT_100M
    return {
        "type": "Polygon",
        "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
    }


def _make_corner_roads() -> list[dict]:
    """South arterial road (30m wide, centerline 15m south of South edge) + East branch road
    (16m wide, centerline 8m east of East edge), intersecting outside the SE corner."""
    x0, y0 = _LON0, _LAT0
    x1, y1 = _LON0 + _DLON_120M, _LAT0 + _DLAT_100M
    south_y = y0 - _DLAT_15M
    east_x = x1 + _DLON_8M
    return [
        {
            "road_id": "rd_south_arterial",
            "name": "天府大道南段",
            "road_class": "主干路",
            "width_m": 30.0,
            "geometry": {
                "type": "LineString",
                "coordinates": [[x0 - _DLON_40M, south_y], [x1 + _DLON_40M, south_y]],
            },
        },
        {
            "road_id": "rd_east_branch",
            "name": "锦悦东支路",
            "road_class": "支路",
            "width_m": 16.0,
            "geometry": {
                "type": "LineString",
                "coordinates": [[east_x, y0 - _DLAT_40M], [east_x, y1 + _DLAT_40M]],
            },
        },
    ]


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _create_dir_link(target: Path, link: Path) -> None:
    """Create a directory symlink, falling back to an unprivileged NTFS junction on Windows."""
    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except OSError:
        pass
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        return
    pytest.skip("OS does not permit creating directory links")


def _remove_dir_link(link: Path) -> None:
    """Remove a directory symlink (POSIX/Windows) or NTFS junction cleanly."""
    if not (link.exists() or link.is_symlink() or link.is_junction()):
        return
    try:
        link.unlink()
    except OSError:
        os.rmdir(link)


def test_corner_parcel_no_access_bars_entry_arrows_and_floating_icons(tmp_path: Path) -> None:
    """Corner parcel bounded by arterial (south) + branch (east):
    - Arterial corner receives ~70m no-vehicular-access clearance; branch corner receives ~30m.
    - Recommended vehicular entry is placed on the lower-class branch road outside the 30m zone.
    - Floating public facility icons (`幼`, `老`) sit inside the setback envelope without overlapping.
    - Overlay GeoJSON emits all 4 required layers.
    """
    assert CONTROL_UNIT_SHEET_REV == "l6e-control-unit-sheet.v1"
    assert MISSING_REGULATORY_LABEL == "未核定（待补录）"
    assert INTERSECTION_NO_ACCESS_M == {"arterial": 70.0, "collector": 50.0, "branch": 30.0}
    assert SCALE_LADDER == (500, 1000, 2000, 5000, 10000)
    assert DXF_LAYER_NAMES == (
        "01_REDLINE",
        "02_BUILDING_CONTROL_LINE",
        "03_NO_ACCESS_BAR",
        "04_ACCESS_ARROWS",
        "05_FACILITY_ICONS",
        "06_CONTROL_TABLE",
    )
    assert FACILITY_ICON_CODES["kindergarten_m2"][0] == "幼"
    assert FACILITY_ICON_CODES["elderly_care_m2"][0] == "老"

    res = compile_control_unit_sheet(
        parcel_ref="CD-A01-03",
        unit_code="CD-A01",
        parcel_name="锦江示范住区03地块",
        land_use_code="R2",
        land_use_name="二类居住用地",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        conditions={
            "max_far": 2.4,
            "max_density_pct": 28.0,
            "max_height_m": 60.0,
            "min_green_ratio_pct": 35.0,
            "min_setback_m": 5.0,
            "road_setbacks_m": {"arterial": 12.0, "branch": 5.0},
            "required_facilities_m2": {
                "kindergarten_m2": 3200.0,
                "elderly_care_m2": 850.0,
            },
        },
        project_dir=tmp_path,
        project_id="proj_l6e_corner",
        write_artifacts=False,
    )

    # Result must be 100% JSON-serializable without leaking raw bytes
    encoded = json.dumps(res, ensure_ascii=False, allow_nan=False)
    assert isinstance(encoded, str)

    assert res["status"] == "ok"
    assert res["operator_rev"] == CONTROL_UNIT_SHEET_REV
    assert res["scale_denominator"] in SCALE_LADDER
    assert 11500.0 <= res["metrics"]["site_area_m2"] <= 12500.0
    assert res["metrics"]["setback_envelope_area_m2"] > 0.0
    assert res["metrics"]["setback_envelope_area_m2"] < res["metrics"]["site_area_m2"]
    assert len(res["redline"]["vertices"]) == 4
    assert [v["label"] for v in res["redline"]["vertices"]] == ["J1", "J2", "J3", "J4"]
    assert len(res["redline"]["edges"]) == 4

    # Access controls: intersection detected, arterial (~70m) & branch (~30m) no-access bars generated
    access = res["access_controls"]
    assert len(access["intersections"]) >= 1
    no_access = access["no_vehicular_access"]
    assert len(no_access) >= 2
    by_class = {seg["road_class"]: seg for seg in no_access}
    assert "arterial" in by_class
    assert "branch" in by_class
    assert 65.0 <= by_class["arterial"]["length_m"] <= 72.0
    assert 26.0 <= by_class["branch"]["length_m"] <= 32.0

    # Recommended vehicular entry prioritized onto lower-class branch road
    veh = access["recommended_vehicular_entry"]
    assert veh is not None
    assert veh["road_class"] == "branch"
    assert veh["road_name"] == "锦悦东支路"
    nx, ny = veh["inward_normal"]
    assert math.isclose(math.hypot(nx, ny), 1.0, rel_tol=1e-3)
    assert nx < -0.9  # Points west (inward from east boundary)

    # Recommended pedestrian entry exists
    ped = access["recommended_pedestrian_entry"]
    assert ped is not None
    assert ped["road_name"] in ("天府大道南段", "锦悦东支路")

    # Floating public facility icons (`幼`, `老`) placed cleanly without overlap
    icons = res["floating_facilities"]
    codes = {ic["code"] for ic in icons}
    assert {"幼", "老"}.issubset(codes)
    assert len(icons) == 2
    dist_icons = math.hypot(icons[0]["x_m"] - icons[1]["x_m"], icons[0]["y_m"] - icons[1]["y_m"])
    assert dist_icons >= (icons[0]["radius_m"] + icons[1]["radius_m"]) * 1.15

    # Overlay GeoJSON layers
    overlay = res["overlay_geojson"]
    assert overlay["type"] == "FeatureCollection"
    layers_present = {f["properties"]["layer"] for f in overlay["features"]}
    assert {"control_redline", "control_setback", "control_no_access", "control_entry_arrow"}.issubset(
        layers_present
    )


def test_locked_l6a_conditions_verbatim_and_missing_honesty(tmp_path: Path) -> None:
    """Locked L6-A planning_conditions_ledger values take strict precedence over conflicting caller
    values (0 numeric contradictions); absent indicators render strictly as `未核定（待补录）`
    (never `0`); real explicit `0.0` (e.g. `min_setback_m = 0.0`) remains `0.0`.
    Also confirms read-only resolution does NOT mutate `harness-proposals.duckdb`.
    """
    pid = "proj_l6e_locked"
    ledger = PlanningConditionsLedgerStore(tmp_path, pid)
    ledger.lock_conditions(
        conditions={
            "landuse_code": "R2",
            "max_far": 2.4,
            "max_density_pct": 28.0,
            "max_height_m": 60.0,
            "min_green_ratio_pct": 35.0,
            "min_setback_m": 0.0,  # real explicit 0 must NOT be turned into 未核定（待补录）
            "required_facilities_m2": {"kindergarten_m2": 3200.0},
        },
        locked_by="human_ui",
        note="成都市规划条件通知书 [2026]018",
    )

    db_file = tmp_path / "harness-proposals.duckdb"
    assert db_file.exists()
    sha_before = _sha256_file(db_file)

    # Pass conflicting unverified caller conditions (both looser and stricter values)
    res, blobs = compile_control_unit_sheet_bundle(
        parcel_ref="CD-B02-01",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        conditions={
            "landuse_code": "C2",  # conflicts with locked R2
            "max_far": 4.0,        # looser than locked 2.4
            "max_density_pct": 45.0,
            "max_height_m": 120.0,
            "min_green_ratio_pct": 15.0,
            "min_setback_m": 10.0,
        },
        project_dir=tmp_path,
        project_id=pid,
        write_artifacts=False,
    )

    # Read-only guarantee on harness-proposals.duckdb
    assert _sha256_file(db_file) == sha_before
    assert not (tmp_path / "workspace.duckdb").exists()

    assert res["locked_conditions_meta"]["locked_active"] is True
    mandatory_by_key = {row["key"]: row for row in res["mandatory_indicators"]}
    guidance_by_key = {row["key"]: row for row in res["guidance_indicators"]}

    # Verbatim locked values (0 numeric contradictions)
    assert mandatory_by_key["land_use"]["value"] == "R2"
    assert mandatory_by_key["max_far"]["value"] == 2.4
    assert mandatory_by_key["max_density_pct"]["value"] == 28.0
    assert mandatory_by_key["max_height_m"]["value"] == 60.0
    assert mandatory_by_key["min_green_ratio_pct"]["value"] == 35.0
    # Real explicit 0.0 stays 0.0, NOT 未核定（待补录）
    assert mandatory_by_key["min_setback_m"]["value"] == 0.0
    assert mandatory_by_key["min_setback_m"]["display"] != MISSING_REGULATORY_LABEL
    assert "0.0" in mandatory_by_key["min_setback_m"]["display"]

    # Absent fields MUST be None + `未核定（待补录）` (never 0)
    assert guidance_by_key["min_far"]["value"] is None
    assert guidance_by_key["min_far"]["display"] == MISSING_REGULATORY_LABEL
    assert guidance_by_key["underground_parking_guidance"]["value"] is None
    assert guidance_by_key["underground_parking_guidance"]["display"] == MISSING_REGULATORY_LABEL
    assert guidance_by_key["skyline_sunlight_guidance"]["value"] is None
    assert guidance_by_key["skyline_sunlight_guidance"]["display"] == MISSING_REGULATORY_LABEL

    # Also test completely missing conditions on an unlocked project: every missing mandatory field renders 未核定（待补录）
    res_empty = compile_control_unit_sheet(
        parcel_ref="CD-EMPTY-01",
        parcel_geometry=_make_corner_parcel_geojson(),
        conditions=None,
        write_artifacts=False,
    )
    empty_mand = {row["key"]: row for row in res_empty["mandatory_indicators"]}
    for key in ("land_use", "max_far", "max_density_pct", "max_height_m", "min_green_ratio_pct", "min_setback_m"):
        assert empty_mand[key]["value"] is None
        assert empty_mand[key]["display"] == MISSING_REGULATORY_LABEL
    assert empty_mand["required_facilities_m2"]["display"] == MISSING_REGULATORY_LABEL
    # Site area is always grounded from projected geometry, never missing
    assert empty_mand["site_area_m2"]["value"] > 10000.0
    assert isinstance(blobs["svg"], bytes) and len(blobs["svg"]) > 500
    assert MISSING_REGULATORY_LABEL in blobs["svg"].decode("utf-8")


def test_svg_layers_300dpi_png_gb45438_and_dxf_roundtrip(tmp_path: Path) -> None:
    """Full artifact compilation & disk persistence verification:
    - SVG is valid XML with all 6 `<g id="...">` groups and embedded GB 45438 `<metadata>`.
    - 300 DPI PNG has crisp high resolution (>= 2400px wide) and verified GB 45438 metadata chunks.
    - Metric R2010 DXF roundtrips via `ezdxf.read()` with `$INSUNITS=6` and all 6 layers populated.
    """
    res, blobs = compile_control_unit_sheet_bundle(
        parcel_ref="CD-C03-08",
        unit_code="CD-C03",
        parcel_name="高新南区08地块",
        land_use_code="R2",
        land_use_name="二类居住用地",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        conditions={
            "max_far": 2.5,
            "min_far": 1.2,
            "max_density_pct": 25.0,
            "max_height_m": 80.0,
            "min_green_ratio_pct": 35.0,
            "min_setback_m": 6.0,
            "parking_per_100m2": 1.0,
            "required_facilities_m2": {
                "kindergarten_m2": 3600.0,
                "community_center_m2": 1200.0,
            },
        },
        solver_receipts={"sunlight": {"min_effective_sunlight_hours": 2.4, "status": "ok"}},
        project_dir=tmp_path,
        project_id="proj_l6e_art",
        origin="ai",
        write_artifacts=True,
    )

    arts = res["artifacts"]
    export_dir = tmp_path / "harness_exports" / "cartography"
    for fmt in ("svg", "png", "dxf"):
        p = Path(arts[fmt]["path"])
        assert p.exists()
        assert p.parent.resolve() == export_dir.resolve()
        disk_bytes = p.read_bytes()
        assert disk_bytes == blobs[fmt]
        assert arts[fmt]["byte_size"] == len(disk_bytes)
        assert arts[fmt]["sha256"] == sha256(disk_bytes).hexdigest()

    # 1. SVG XML well-formedness, required <g id="..."> layers & GB 45438 metadata
    svg_root = ET.fromstring(blobs["svg"])
    assert svg_root.tag.endswith("svg")
    g_id_list = [
        el.attrib["id"]
        for el in svg_root.iter()
        if el.tag.endswith("g") and "id" in el.attrib
    ]
    for req_gid in ("redline", "setback", "no_access", "access_arrows", "facility_icons", "control_table"):
        assert g_id_list.count(req_gid) == 1, f"Expected exactly 1 <g id='{req_gid}'>, got {g_id_list.count(req_gid)}"

    svg_text = blobs["svg"].decode("utf-8")
    assert "GB 45438-2025" in svg_text
    assert "http://www.tc260.org.cn/ns/AIGC/1.0/" in svg_text
    assert f"1:{res['scale_denominator']}" in svg_text
    produce_id = res["gb45438_metadata"]["AIGC"]["ProduceID"]
    assert produce_id in svg_text

    # 2. 300 DPI PNG resolution & GB 45438 metadata chunks
    with Image.open(BytesIO(blobs["png"])) as img:
        w, h = img.size
        assert w >= 2400
        assert h >= 1600
    gb_read = read_png_gb45438_metadata(blobs["png"])
    assert gb_read is not None
    assert gb_read["standard"] == "GB 45438-2025"
    assert gb_read["AIGC"]["Label"] == "1"
    assert gb_read["AIGC"]["ProduceID"] == produce_id
    assert gb_read["ai_generated"] is True
    assert gb_read["xmp_present"] is True

    # Verify human origin marks Label == "0"
    _, human_blobs = compile_control_unit_sheet_bundle(
        parcel_ref="CD-C03-09",
        parcel_geometry=_make_corner_parcel_geojson(),
        origin="human",
        write_artifacts=False,
    )
    gb_human = read_png_gb45438_metadata(human_blobs["png"])
    assert gb_human is not None
    assert gb_human["AIGC"]["Label"] == "0"
    assert gb_human["ai_generated"] is False

    # 3. Metric R2010 DXF roundtrip via ezdxf.read()
    doc = ezdxf.read(StringIO(blobs["dxf"].decode("utf-8")))
    assert doc.dxfversion == "AC1024"
    assert int(doc.header.get("$INSUNITS", 0)) == 6
    layer_names = {str(lyr.dxf.name) for lyr in doc.layers}
    for req_layer in DXF_LAYER_NAMES:
        assert req_layer in layer_names, f"Missing DXF layer {req_layer}"

    entity_layers = {str(e.dxf.layer) for e in doc.modelspace()}
    for req_layer in DXF_LAYER_NAMES:
        assert req_layer in entity_layers, f"No entities drawn on DXF layer {req_layer}"

    custom_vars = dict(doc.header.custom_vars)
    assert custom_vars.get("GB45438_STANDARD") == "GB 45438-2025"
    assert "GB45438_AIGC" in custom_vars
    assert json.loads(custom_vars["GB45438_AIGC"])["ProduceID"] == produce_id


def test_setback_collapse_and_compute_access_controls_direct() -> None:
    """When setbacks collapse the buildable envelope to empty, compiler records
    `SETBACK_COLLAPSED_ENVELOPE` warning and `status='blocked'` while still rendering safely.
    """
    # Small ~16m x 16m parcel with 10m min_setback_m -> collapses completely
    dx = 16.0 / 95785.0
    dy = 16.0 / 110865.0
    tiny_poly = {
        "type": "Polygon",
        "coordinates": [[[_LON0, _LAT0], [_LON0 + dx, _LAT0], [_LON0 + dx, _LAT0 + dy], [_LON0, _LAT0 + dy], [_LON0, _LAT0]]],
    }
    res, blobs = compile_control_unit_sheet_bundle(
        parcel_ref="CD-TINY-01",
        parcel_geometry=tiny_poly,
        conditions={
            "min_setback_m": 10.0,
            "required_facilities_m2": {"health_station_m2": 300.0},
        },
        write_artifacts=False,
    )
    assert res["status"] == "blocked"
    assert "SETBACK_COLLAPSED_ENVELOPE" in res["warnings"]
    assert res["metrics"]["setback_envelope_area_m2"] == 0.0
    assert len(res["floating_facilities"]) == 1
    assert res["floating_facilities"][0]["code"] == "卫"
    # SVG & DXF still parse cleanly
    ET.fromstring(blobs["svg"])
    ezdxf.read(StringIO(blobs["dxf"].decode("utf-8")))

    # Mildly self-intersecting bowtie polygon repaired safely instead of crashing
    x0, y0 = _LON0, _LAT0
    x1, y1 = _LON0 + _DLON_120M, _LAT0 + _DLAT_100M
    bowtie = {
        "type": "Polygon",
        "coordinates": [[[x0, y0], [x1, y1], [x1, y0], [x0, y1], [x0, y0]]],
    }
    repaired_res = compile_control_unit_sheet(
        parcel_ref="CD-BOWTIE-01",
        parcel_geometry=bowtie,
        conditions={"parking_spaces": 120, "pocket_park_m2": 600},
        write_artifacts=False,
    )
    assert "PARCEL_GEOMETRY_REPAIRED" in repaired_res["warnings"]
    assert repaired_res["metrics"]["site_area_m2"] > 0.0
    assert {ic["code"] for ic in repaired_res["floating_facilities"]} == {"P", "绿"}

    # Direct metric call to compute_access_controls
    from shapely.geometry import LineString, Polygon

    parcel_m = Polygon([(0.0, 0.0), (120.0, 0.0), (120.0, 100.0), (0.0, 100.0)])
    roads_m = [
        {"road_id": "r1", "name": "主干道A", "road_class": "arterial", "width_m": 30.0, "geometry": LineString([(-30.0, -15.0), (160.0, -15.0)])},
        {"road_id": "r2", "name": "支路B", "road_class": "branch", "width_m": 16.0, "geometry": LineString([(128.0, -40.0), (128.0, 140.0)])},
    ]
    ac = compute_access_controls(parcel_m, roads_m)
    assert len(ac["intersections"]) == 1
    assert ac["recommended_vehicular_entry"]["road_class"] == "branch"
    assert any(s["road_class"] == "arterial" and math.isclose(s["length_m"], 70.0, abs_tol=0.5) for s in ac["no_vehicular_access"])
    assert any(s["road_class"] == "branch" and math.isclose(s["length_m"], 30.0, abs_tol=0.5) for s in ac["no_vehicular_access"])


def test_invalid_geometry_and_path_traversal_guards(tmp_path: Path) -> None:
    """Reject empty/non-polygon/NaN/Inf/bool coordinates and symlink/traversal paths."""
    # Non-polygon
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-1",
            parcel_geometry={"type": "LineString", "coordinates": [[104.07, 30.67], [104.08, 30.67]]},
            write_artifacts=False,
        )

    # NaN coordinate
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-2",
            parcel_geometry={
                "type": "Polygon",
                "coordinates": [[[float("nan"), 30.67], [104.071, 30.67], [104.071, 30.671], [float("nan"), 30.67]]],
            },
            write_artifacts=False,
        )

    # Inf coordinate
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-3",
            parcel_geometry={
                "type": "Polygon",
                "coordinates": [[[float("inf"), 30.67], [104.071, 30.67], [104.071, 30.671], [float("inf"), 30.67]]],
            },
            write_artifacts=False,
        )

    # Bool coordinate
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-4",
            parcel_geometry={
                "type": "Polygon",
                "coordinates": [[[True, 30.67], [104.071, 30.67], [104.071, 30.671], [True, 30.67]]],
            },
            write_artifacts=False,
        )

    # Bool road coordinate
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-5",
            parcel_geometry=_make_corner_parcel_geojson(),
            abutting_roads=[{"name": "bad", "geometry": {"type": "LineString", "coordinates": [[False, 30.67], [104.08, 30.67]]}}],
            write_artifacts=False,
        )

    # Empty parcel_ref
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="   ",
            parcel_geometry=_make_corner_parcel_geojson(),
            write_artifacts=False,
        )

    # Bool scale_denominator & non-dict conditions
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-6",
            parcel_geometry=_make_corner_parcel_geojson(),
            scale_denominator=True,  # type: ignore[arg-type]
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="BAD-6B",
            parcel_geometry=_make_corner_parcel_geojson(),
            conditions=["not", "a", "dict"],  # type: ignore[arg-type]
            write_artifacts=False,
        )

    # Traversal sheet_id rejected
    with pytest.raises(StoreError):
        compile_control_unit_sheet_bundle(
            parcel_ref="BAD-7",
            parcel_geometry=_make_corner_parcel_geojson(),
            project_dir=tmp_path,
            project_id="proj_trav",
            sheet_id="../escape",
            write_artifacts=True,
        )

    # Symlink / junction guard on harness_exports BEFORE mkdir or write
    outside = tmp_path / "outside_target"
    outside.mkdir()
    proj = tmp_path / "proj_symlink_test"
    proj.mkdir()
    link_path = proj / "harness_exports"
    _create_dir_link(outside, link_path)
    try:
        with pytest.raises(ValueError):
            compile_control_unit_sheet(
                parcel_ref="SYM-01",
                parcel_geometry=_make_corner_parcel_geojson(),
                project_dir=proj,
                project_id="proj_sym",
                write_artifacts=True,
            )
        assert list(outside.iterdir()) == []
    finally:
        _remove_dir_link(link_path)


def test_control_unit_sheet_store_crud_409_400_corrupt_json_and_ro_immutability(tmp_path: Path) -> None:
    """ControlUnitSheetStore:
    - Read on non-existent project returns None/[] without creating folder or DB.
    - Save/get/list roundtrip works; duplicate sheet_id raises StoreError(409).
    - Invalid limits (`'²'`, bool, <=0, >200, non-int float, NaN) raise StoreError('INVALID_LIMIT', 400).
    - Corrupt JSON in persisted row does not crash read methods.
    - Read methods keep `harness-proposals.duckdb` 0-byte SHA-256 unchanged.
    """
    missing_dir = tmp_path / "never_created"
    ro_store = ControlUnitSheetStore(missing_dir, "proj_missing")
    assert ro_store.get_sheet("cus_does_not_exist") is None
    assert ro_store.list_sheets() == []
    assert not missing_dir.exists()

    proj_dir = tmp_path / "proj_store"
    store = ControlUnitSheetStore(proj_dir, "proj_l6e_store")

    compiled = compile_control_unit_sheet(
        parcel_ref="CD-ST-01",
        unit_code="CD-ST",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        project_dir=proj_dir,
        project_id="proj_l6e_store",
        write_artifacts=True,
    )

    saved = store.save_sheet(result=compiled, sheet_id="cus_fixed_001")
    assert saved["sheet_id"] == "cus_fixed_001"
    assert saved["parcel_ref"] == "CD-ST-01"

    # Duplicate sheet_id -> 409
    with pytest.raises(StoreError) as dup_exc:
        store.save_sheet(result=compiled, sheet_id="cus_fixed_001")
    assert dup_exc.value.code == "DUPLICATE_SHEET_ID"
    assert dup_exc.value.status_code == 409

    # Invalid limits -> 400
    for bad_limit in ("²", True, False, 0, -3, 201, 1.5, float("nan"), "abc", ""):
        with pytest.raises(StoreError) as lim_exc:
            store.list_sheets(limit=bad_limit)  # type: ignore[arg-type]
        assert lim_exc.value.code == "INVALID_LIMIT"
        assert lim_exc.value.status_code == 400

    # Valid string ASCII digit limit works
    listed = store.list_sheets(limit="10")  # type: ignore[arg-type]
    assert len(listed) == 1
    assert listed[0]["sheet_id"] == "cus_fixed_001"

    # 0-byte SHA-256 read-only immutability
    db_file = proj_dir / "harness-proposals.duckdb"
    assert db_file.exists()
    sha_before = _sha256_file(db_file)
    fetched = store.get_sheet("cus_fixed_001")
    assert fetched is not None
    assert fetched["sheet_id"] == "cus_fixed_001"
    assert fetched["result"]["parcel_ref"] == "CD-ST-01"
    assert len(store.list_sheets(limit=200)) == 1
    assert _sha256_file(db_file) == sha_before
    assert not (proj_dir / "workspace.duckdb").exists()

    # Corrupt JSON safety: corrupt result_json directly in DuckDB and confirm reads still succeed
    with closing(duckdb.connect(str(db_file), config=_DB_CONFIG)) as db:
        db.execute(
            "UPDATE control_unit_sheets SET result_json = '{corrupt_json' WHERE sheet_id = ?",
            ["cus_fixed_001"],
        )
    sha_corrupt = _sha256_file(db_file)
    fetched_corrupt = store.get_sheet("cus_fixed_001")
    assert fetched_corrupt is not None
    assert fetched_corrupt["result"] == {}
    listed_corrupt = store.list_sheets(limit=10)
    assert len(listed_corrupt) == 1
    assert listed_corrupt[0]["result"] == {}
    assert _sha256_file(db_file) == sha_corrupt

    # Symlink / junction project folder rejected BEFORE mkdir
    outside = tmp_path / "outside_store"
    outside.mkdir()
    sym_proj = tmp_path / "sym_proj_store"
    _create_dir_link(outside, sym_proj)
    try:
        sym_store = ControlUnitSheetStore(sym_proj, "proj_sym_store")
        with pytest.raises(ValueError):
            sym_store.save_sheet(result=compiled, sheet_id="cus_sym_001")
        assert not (outside / "harness-proposals.duckdb").exists()
    finally:
        _remove_dir_link(sym_proj)


def test_b1_windows_ads_reserved_names_relative_and_dotdot_paths(tmp_path: Path) -> None:
    """B1: Reject NTFS ADS (`:`), Windows reserved device names, `..`, trailing `.`,
    and relative / `..` project_dir paths up front BEFORE rendering or creating directories.
    """
    bad_sheet_ids = [
        "cus:ads",
        "cus:stream.txt",
        "bad..id",
        "trailing.",
        "CON",
        "con",
        "nul",
        "AUX",
        "aux.1",
        "prn.svg",
        "COM1",
        "com9.dxf",
        "LPT1",
        "lpt9.png",
    ]
    for bad_id in bad_sheet_ids:
        with pytest.raises(StoreError) as exc_info:
            compile_control_unit_sheet_bundle(
                parcel_ref="CD-B1-01",
                parcel_geometry=_make_corner_parcel_geojson(),
                project_dir=tmp_path,
                project_id="proj_b1",
                sheet_id=bad_id,
                write_artifacts=True,
            )
        assert exc_info.value.code == "INVALID_SHEET_ID"

    # Store must also reject reserved/ADS sheet_ids
    store = ControlUnitSheetStore(tmp_path / "store_b1", "proj_b1")
    for bad_id in ("cus:ads", "CON", "aux.1", "a..b"):
        with pytest.raises(StoreError) as s_exc:
            store.get_sheet(bad_id)
        assert s_exc.value.code == "INVALID_SHEET_ID"

    # Relative project_dir rejected up front
    with pytest.raises(ValueError):
        compile_control_unit_sheet_bundle(
            parcel_ref="CD-B1-REL",
            parcel_geometry=_make_corner_parcel_geojson(),
            project_dir=Path("relative_proj_dir"),
            project_id="proj_b1",
            write_artifacts=True,
        )

    # Path with `..` component rejected up front
    dotdot_dir = tmp_path / "sub_a" / ".." / "sub_b"
    with pytest.raises(ValueError):
        compile_control_unit_sheet_bundle(
            parcel_ref="CD-B1-DOTDOT",
            parcel_geometry=_make_corner_parcel_geojson(),
            project_dir=dotdot_dir,
            project_id="proj_b1",
            write_artifacts=True,
        )
    assert not (tmp_path / "sub_b").exists()


def test_b2_per_field_lock_provenance_and_road_setbacks_alias_canonicalization(tmp_path: Path) -> None:
    """B2: Mark `source='locked_ledger', verified=True` strictly per locked field/facility key,
    and canonicalize `road_setbacks_m` aliases (`主干路` <-> `arterial`) during lock resolution.
    """
    pid = "proj_l6e_b2"
    ledger = PlanningConditionsLedgerStore(tmp_path, pid)
    ledger.lock_conditions(
        conditions={
            "max_far": 2.4,
            "road_setbacks_m": {"主干路": 14.0},
            "required_facilities_m2": {"kindergarten_m2": 3200.0},
        },
        locked_by="human_ui",
    )

    res = compile_control_unit_sheet(
        parcel_ref="CD-B2-01",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        conditions={
            "max_far": 3.8,          # conflicts with locked 2.4
            "max_height_m": 75.0,    # unverified caller field (NOT locked!)
            "road_setbacks_m": {"arterial": 6.0, "branch": 4.0},  # alias conflict with locked 主干路=14.0
            "required_facilities_m2": {
                "kindergarten_m2": 1000.0,  # conflicts with locked 3200.0
                "elderly_care_m2": 600.0,   # unverified caller facility
            },
        },
        project_dir=tmp_path,
        project_id=pid,
        write_artifacts=False,
    )

    mand = {row["key"]: row for row in res["mandatory_indicators"]}
    # Locked field -> verified=True, source='locked_ledger'
    assert mand["max_far"]["value"] == 2.4
    assert mand["max_far"]["source"] == "locked_ledger"
    assert mand["max_far"]["verified"] is True

    # Unverified caller field on partially locked project -> MUST NOT claim locked_ledger / verified=True
    assert mand["max_height_m"]["value"] == 75.0
    assert mand["max_height_m"]["source"] == "caller_unverified"
    assert mand["max_height_m"]["verified"] is False

    # Mixed required_facilities_m2 -> per-key provenance preserved, overall verified=False
    fac_row = mand["required_facilities_m2"]
    assert fac_row["value"]["kindergarten_m2"] == 3200.0
    assert fac_row["value"]["elderly_care_m2"] == 600.0
    assert fac_row["verified"] is False
    assert fac_row["field_sources"]["kindergarten_m2"] == "locked_ledger"
    assert fac_row["field_sources"]["elderly_care_m2"] == "caller_unverified"

    # Canonicalized road_setbacks_m: locked `主干路: 14.0` overrides caller `arterial: 6.0`
    assert res["effective_conditions"]["road_setbacks_m"]["arterial"] == 14.0
    assert "road_setbacks_m" in res["locked_conditions_meta"]["clamped_fields"]
    arterial_edges = [e for e in res["redline"]["edges"] if e["road_class"] == "arterial"]
    assert arterial_edges and arterial_edges[0]["setback_m"] == 14.0


def test_b3_svg_access_arrow_shapes_xml_ctrl_chars_and_mathtext_safety() -> None:
    """B3: `<g id='access_arrows'>` contains actual `<path>` arrow shapes AND `<text>` labels;
    XML 1.0 control characters and malformed Matplotlib mathtext `$\\frac{1}{$` never crash or leak.
    """
    roads = _make_corner_roads()
    roads[0]["name"] = "天府$A\\frac{1}{$大道\x00\x07\n南段"
    roads[1]["name"] = "锦悦$B_2^{$支路\x1b"

    res, blobs = compile_control_unit_sheet_bundle(
        parcel_ref="CD-$\\frac{1}{$-01\x00\x08",
        unit_code="UNIT\x0b$x^2_",
        parcel_name="示例$100\\alpha{\x1f\r\n地块",
        land_use_code="R2",
        land_use_name="居住$R2\x0c用地",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=roads,
        conditions={"protected_heritage_notes": "保护$\\sqrt{\x01遗址"},
        write_artifacts=False,
    )

    # Sanitized metadata has zero illegal XML control chars
    for txt in (res["parcel_ref"], res["unit_code"], res["parcel_name"]):
        assert not any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in txt)

    # SVG is valid XML and `<g id='access_arrows'>` contains BOTH arrow <path> shapes and <text> labels
    svg_root = ET.fromstring(blobs["svg"])
    arrow_groups = [el for el in svg_root.iter() if el.tag.endswith("g") and el.attrib.get("id") == "access_arrows"]
    assert len(arrow_groups) == 1
    arrow_g = arrow_groups[0]
    path_els = [el for el in arrow_g.iter() if el.tag.endswith("path")]
    text_els = [el for el in arrow_g.iter() if el.tag.endswith("text")]
    assert len(path_els) >= 2, f"Expected arrow <path> shapes inside <g id='access_arrows'>, got {len(path_els)}"
    assert len(text_els) >= 2, f"Expected arrow <text> labels inside <g id='access_arrows'>, got {len(text_els)}"

    # DXF also parses cleanly
    ezdxf.read(StringIO(blobs["dxf"].decode("utf-8")))


def test_i4_i5_polygon_with_hole_and_concave_u_courtyard_occlusion() -> None:
    """I4: Polygons with holes render with compound paths, emit hole rings in DXF `02_BUILDING_CONTROL_LINE`,
    and apply setback clearance around interior holes.
    I5: Concave parcel self-occlusion prevents an inner edge from falsely matching an exterior road.
    """
    # I4: 120m x 100m parcel with 30m x 30m central hole
    x0, y0 = _LON0, _LAT0
    x1, y1 = _LON0 + _DLON_120M, _LAT0 + _DLAT_100M
    hx0 = _LON0 + 45.0 / 95785.0
    hx1 = _LON0 + 75.0 / 95785.0
    hy0 = _LAT0 + 35.0 / 110865.0
    hy1 = _LAT0 + 65.0 / 110865.0
    holed_parcel = {
        "type": "Polygon",
        "coordinates": [
            [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]],
            [[hx0, hy0], [hx0, hy1], [hx1, hy1], [hx1, hy0], [hx0, hy0]],
        ],
    }

    res_hole, blobs_hole = compile_control_unit_sheet_bundle(
        parcel_ref="CD-HOLE-01",
        parcel_geometry=holed_parcel,
        conditions={"min_setback_m": 5.0},
        write_artifacts=False,
    )
    # Parcel area ≈ 120*100 - 30*30 = 11,100 m².
    # Setback envelope: outer inset 5m -> 110*90 = 9,900 m²; hole expands outward 5m -> 40*40 = 1,600 m²;
    # net buildable envelope ≈ 8,300 m² (WITHOUT hole setback it would be ~9,000 m²!).
    assert 10800.0 <= res_hole["metrics"]["site_area_m2"] <= 11400.0
    assert 8050.0 <= res_hole["metrics"]["setback_envelope_area_m2"] <= 8550.0

    # DXF `02_BUILDING_CONTROL_LINE` must emit BOTH exterior and interior hole polylines
    doc_hole = ezdxf.read(StringIO(blobs_hole["dxf"].decode("utf-8")))
    sb_lwpolys = [
        e for e in doc_hole.modelspace()
        if e.dxftype() == "LWPOLYLINE" and str(e.dxf.layer) == "02_BUILDING_CONTROL_LINE"
    ]
    assert len(sb_lwpolys) >= 2
    ET.fromstring(blobs_hole["svg"])

    # I5: C-shaped concave parcel (opening East, with a bottom wing at y in [0, 12]
    # shielding an inner South-facing edge at y=24 from the South road at y=-5)
    from shapely.geometry import LineString, Polygon

    c_parcel = Polygon([
        (0.0, 0.0),
        (100.0, 0.0),
        (100.0, 12.0),
        (20.0, 12.0),
        (20.0, 24.0),
        (100.0, 24.0),
        (100.0, 80.0),
        (0.0, 80.0),
    ])
    south_road = [
        {
            "road_id": "rd_south",
            "name": "南侧主干路",
            "road_class": "arterial",
            "width_m": 10.0,
            "geometry": LineString([(-20.0, -5.0), (120.0, -5.0)]),
        }
    ]
    ac = compute_access_controls(c_parcel, south_road)
    # ONLY the outer bottom edge (length 100m at y=0) should match the South road,
    # NOT the occluded inner courtyard ceiling (length 80m at y=24)!
    matched_lengths = [s["length_m"] for s in ac["eligible_access"]]
    assert len(matched_lengths) == 1
    assert math.isclose(matched_lengths[0], 100.0, abs_tol=0.5)


def test_i6_i7_png_phys_300dpi_and_narrow_parcel_icon_packing() -> None:
    """I6: Stamped PNG preserves 300 DPI `pHYs` chunk AND all GB 45438 chunks.
    I7: Narrow parcel with 6 floating facilities packs all icons strictly inside the setback
    envelope with pairwise spacing >= 2.05 * radius_m.
    """
    # I6: 300 DPI pHYs + GB 45438 metadata preserved simultaneously
    _, blobs = compile_control_unit_sheet_bundle(
        parcel_ref="CD-DPI-01",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        origin="ai",
        write_artifacts=False,
    )
    with Image.open(BytesIO(blobs["png"])) as img:
        assert "dpi" in img.info, "Missing PNG pHYs DPI metadata"
        assert round(img.info["dpi"][0]) == 300
        assert round(img.info["dpi"][1]) == 300
    gb_read = read_png_gb45438_metadata(blobs["png"])
    assert gb_read is not None
    assert gb_read["standard"] == "GB 45438-2025"
    assert gb_read["AIGC"]["Label"] == "1"
    assert gb_read["xmp_present"] is True

    # I7: Narrow 14m (E-W) x 75m (N-S) parcel with 6 floating icons
    dx14 = 14.0 / 95785.0
    dy75 = 75.0 / 110865.0
    narrow_parcel = {
        "type": "Polygon",
        "coordinates": [[
            [_LON0, _LAT0],
            [_LON0 + dx14, _LAT0],
            [_LON0 + dx14, _LAT0 + dy75],
            [_LON0, _LAT0 + dy75],
            [_LON0, _LAT0],
        ]],
    }
    res_narrow = compile_control_unit_sheet(
        parcel_ref="CD-NARROW-01",
        parcel_geometry=narrow_parcel,
        conditions={
            "min_setback_m": 1.0,
            "required_facilities_m2": {
                "kindergarten_m2": 1200.0,
                "elderly_care_m2": 600.0,
                "community_center_m2": 800.0,
                "health_station_m2": 400.0,
            },
            "parking_spaces": 50,
            "pocket_park_m2": 300.0,
        },
        write_artifacts=False,
    )
    icons = res_narrow["floating_facilities"]
    assert len(icons) == 6
    # Verify all 6 icons sit strictly inside the setback polygon (projected from overlay_geojson)
    from desktop.backend.harness_planning import build_analysis_plane
    from shapely.geometry import Point, shape

    sb_feats = [f for f in res_narrow["overlay_geojson"]["features"] if f["properties"]["layer"] == "control_setback"]
    assert len(sb_feats) == 1
    sb_wgs = shape(sb_feats[0]["geometry"])
    plane = build_analysis_plane([sb_wgs], crs="EPSG:4326", analysis_crs=res_narrow["analysis_crs"])
    sb_proj = plane.project(sb_wgs)
    for ic in icons:
        pt = Point(ic["x_m"], ic["y_m"])
        assert sb_proj.buffer(0.05).covers(pt), f"Icon {ic['code']} placed outside setback envelope"
    for i in range(len(icons)):
        for j in range(i + 1, len(icons)):
            d = math.hypot(icons[i]["x_m"] - icons[j]["x_m"], icons[i]["y_m"] - icons[j]["y_m"])
            assert d >= icons[i]["radius_m"] * 2.05


def test_i8_i9_m10_m11_m12_bounds_threads_t_junction_setback_basis_and_polish() -> None:
    """I8: Physical bounds validation on unlocked conditions.
    I9: Thread-safe concurrent OO Matplotlib rendering.
    M10: Mid-block T-intersection clearance includes `other_hw`.
    M11: `setback_basis` reports `default_code_reference` when class default > `min_setback_m`.
    M12: Direct `width_m` validation, unclosed context polygon rejection, and `sheet_id` forwarding.
    """
    # I8: Physical bounds validation on unlocked numeric conditions
    invalid_condition_cases = [
        {"max_far": 0.0},
        {"max_far": -1.5},
        {"min_far": 0.0},
        {"min_far": -0.5},
        {"min_far": 3.0, "max_far": 2.0},
        {"max_density_pct": -1.0},
        {"max_density_pct": 105.0},
        {"min_green_ratio_pct": -5.0},
        {"min_green_ratio_pct": 120.0},
        {"max_height_m": 0.0},
        {"max_height_m": -10.0},
        {"min_setback_m": -2.0},
        {"parking_per_100m2": -0.5},
    ]
    for bad_cond in invalid_condition_cases:
        with pytest.raises(ValueError):
            compile_control_unit_sheet(
                parcel_ref="CD-I8-BAD",
                parcel_geometry=_make_corner_parcel_geojson(),
                conditions=bad_cond,
                write_artifacts=False,
            )

    # I9: Concurrent rendering across threads without pyplot global state conflicts
    from concurrent.futures import ThreadPoolExecutor

    def _compile_one(idx: int) -> tuple[dict, dict[str, bytes]]:
        return compile_control_unit_sheet_bundle(
            parcel_ref=f"CD-THR-{idx}",
            parcel_geometry=_make_corner_parcel_geojson(),
            abutting_roads=_make_corner_roads(),
            write_artifacts=False,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_compile_one, i) for i in range(2)]
        results = [f.result() for f in futs]
    for res_t, blobs_t in results:
        assert res_t["status"] == "ok"
        ET.fromstring(blobs_t["svg"])
        ezdxf.read(StringIO(blobs_t["dxf"].decode("utf-8")))

    # M10: Mid-block T-intersection clearance includes crossing road half-width `other_hw`
    from shapely.geometry import LineString, Polygon

    long_parcel = Polygon([(0.0, 0.0), (200.0, 0.0), (200.0, 80.0), (0.0, 80.0)])
    t_roads = [
        {
            "road_id": "r_main",
            "name": "主干路",
            "road_class": "arterial",
            "width_m": 30.0,
            "geometry": LineString([(-20.0, -15.0), (220.0, -15.0)]),
        },
        {
            "road_id": "r_stem",
            "name": "丁字支路",
            "road_class": "branch",
            "width_m": 20.0,  # other_hw = 10.0m
            "geometry": LineString([(100.0, -15.0), (100.0, -80.0)]),
        },
    ]
    ac_t = compute_access_controls(long_parcel, t_roads)
    assert len(ac_t["no_vehicular_access"]) == 1
    # [100 - 10 - 70, 100 + 10 + 70] = [20, 180] -> length = 160m
    assert math.isclose(ac_t["no_vehicular_access"][0]["length_m"], 160.0, abs_tol=0.5)

    # M11: `setback_basis` reports `default_code_reference` when class default (10m arterial) > min_setback_m (5m)
    res_m11 = compile_control_unit_sheet(
        parcel_ref="CD-M11-01",
        parcel_geometry=_make_corner_parcel_geojson(),
        abutting_roads=_make_corner_roads(),
        conditions={"min_setback_m": 5.0},
        sheet_id="cus_m11_forwarded",
        write_artifacts=False,
    )
    assert res_m11["metrics"]["setback_basis"] == "default_code_reference"
    # M12: `sheet_id` forwarded cleanly through `compile_control_unit_sheet`
    assert res_m11["sheet_id"] == "cus_m11_forwarded"

    # M12: `compute_access_controls` rejects bool/negative width_m
    for bad_w in (True, -5.0, float("nan")):
        with pytest.raises(ValueError):
            compute_access_controls(
                long_parcel,
                [{"road_id": "r_bad", "width_m": bad_w, "geometry": LineString([(0.0, -10.0), (200.0, -10.0)])}],
            )

    # M12: `_parse_context_polygons` rejects unclosed polygon ring
    with pytest.raises(ValueError):
        compile_control_unit_sheet(
            parcel_ref="CD-M12-UNCLOSED",
            parcel_geometry=_make_corner_parcel_geojson(),
            adjacent_parcels=[
                {
                    "type": "Polygon",
                    "coordinates": [[[_LON0, _LAT0], [_LON0 + _DLON_15M, _LAT0], [_LON0 + _DLON_15M, _LAT0 + _DLAT_15M], [_LON0, _LAT0 + _DLAT_15M]]],
                }
            ],
            write_artifacts=False,
        )
