"""Tests for L6-E Task 2: Zero-Drift Georeferenced Vector Spatial Structure Diagram Compiler
(`desktop.backend.harness_cartography.structure_diagrams`).

Covers:
- All 4 diagram kinds (`spatial_structure`, `view_corridor_skyline`, `slow_mobility_loop`,
  `renewal_action_map`) producing XML-verified Illustrator-editable layered SVG with all 11
  required `<g id="...">` groups, muted figure-ground basemap, north arrow, metric scale bar,
  deterministic scale ladder rounding, GB 45438-2025 metadata, 300 DPI PNG stamped via
  `stamp_png_gb45438`, overlay GeoJSON, and mathematical zero-drift coordinate alignment.
- C2 adversarial raw-coordinate injection guard (`ContractError` / `RAW_COORDINATES_FORBIDDEN`).
- C3 missing-basemap & unresolved-semantic-ref honesty (`status="insufficient_data"`, 0 files).
- Pre-`mkdir` path validation (`_checked_file`) preventing stray directory creation.
- `StructureDiagramStore` CRUD, 409 duplicate, 400 strict limit validation, corrupt-JSON
  resilience, and 0-byte SHA-256 read-only DuckDB immutability.
"""
from __future__ import annotations

import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

import duckdb
from PIL import Image
from pyproj import Transformer
import pytest

from desktop.backend.harness_cartography.structure_diagrams import (
    ALLOWED_DIAGRAM_KINDS,
    ALLOWED_RENEWAL_ACTIONS,
    REQUIRED_SVG_LAYERS,
    SCALE_LADDER,
    STRUCTURE_DIAGRAM_REV,
    ContractError,
    StructureDiagramStore,
    assert_semantic_spec_no_raw_coords,
    compile_spatial_structure_diagram,
)
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_HUMAN_SHORT,
    GB45438_STANDARD,
    GB45438_XMP_NS,
    read_png_gb45438_metadata,
)
from desktop.backend.harness_sp1.store import StoreError

# Deterministic UTM Zone 48N (Chengdu area) <-> WGS-84 helpers so every test fixture has exact metric truth
_ORIGIN_X = 412000.0
_ORIGIN_Y = 3393000.0
_TO_WGS = Transformer.from_crs("EPSG:32648", "EPSG:4326", always_xy=True).transform


def _xy(dx: float, dy: float) -> tuple[float, float]:
    return (_ORIGIN_X + dx, _ORIGIN_Y + dy)


def _pt_wgs(dx: float, dy: float) -> dict[str, Any]:
    lon, lat = _TO_WGS(_ORIGIN_X + dx, _ORIGIN_Y + dy)
    return {"type": "Point", "coordinates": [lon, lat]}


def _line_wgs(pts: list[tuple[float, float]]) -> dict[str, Any]:
    return {
        "type": "LineString",
        "coordinates": [list(_TO_WGS(_ORIGIN_X + dx, _ORIGIN_Y + dy)) for dx, dy in pts],
    }


def _rect_wgs(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return {
        "type": "Polygon",
        "coordinates": [[list(_TO_WGS(_ORIGIN_X + dx, _ORIGIN_Y + dy)) for dx, dy in ring]],
    }


def _courtyard_wgs(
    x0: float, y0: float, x1: float, y1: float, hx0: float, hy0: float, hx1: float, hy1: float
) -> dict[str, Any]:
    outer = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    inner = [(hx0, hy0), (hx0, hy1), (hx1, hy1), (hx1, hy0), (hx0, hy0)]
    return {
        "type": "Polygon",
        "coordinates": [
            [list(_TO_WGS(_ORIGIN_X + dx, _ORIGIN_Y + dy)) for dx, dy in outer],
            [list(_TO_WGS(_ORIGIN_X + dx, _ORIGIN_Y + dy)) for dx, dy in inner],
        ],
    }


def _file_sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _build_grounded_basemap() -> dict[str, Any]:
    """Build a realistic 360m x 260m metric-grounded urban block basemap in WGS-84."""
    return {
        "boundary": {
            "type": "Feature",
            "properties": {"id": "SITE-01", "name": "滨河历史更新片区红线"},
            "geometry": _rect_wgs(0, 0, 360, 260),
        },
        "water": [
            {
                "type": "Feature",
                "properties": {"id": "W-RIVER", "name": "锦江支渠"},
                "geometry": _rect_wgs(0, 0, 360, 24),
            }
        ],
        "parcels": [
            {
                "type": "Feature",
                "properties": {"parcel_ref": "P-NW", "name": "西北文创地块"},
                "geometry": _rect_wgs(20, 145, 165, 240),
            },
            {
                "type": "Feature",
                "properties": {"parcel_ref": "P-NE", "name": "东北商务地块"},
                "geometry": _rect_wgs(195, 145, 340, 240),
            },
            {
                "type": "Feature",
                "properties": {"parcel_ref": "P-SW", "name": "西南历史街区地块"},
                "geometry": _rect_wgs(20, 42, 165, 120),
            },
            {
                "type": "Feature",
                "properties": {"parcel_ref": "P-SE", "name": "东南滨水活力地块"},
                "geometry": _rect_wgs(195, 42, 340, 120),
            },
        ],
        "roads": [
            {
                "type": "Feature",
                "properties": {"road_ref": "R-MAIN", "name": "东西发展主轴大道"},
                "geometry": _line_wgs([(0, 132), (180, 132), (360, 132)]),
            },
            {
                "type": "Feature",
                "properties": {"road_ref": "R-CROSS", "name": "南北历史街巷轴"},
                "geometry": _line_wgs([(180, 28), (180, 132), (180, 255)]),
            },
            {
                "type": "Feature",
                "properties": {"road_ref": "R-RIVER", "name": "滨水慢行绿道"},
                "geometry": _line_wgs([(10, 32), (180, 32), (350, 32)]),
            },
            {
                "type": "Feature",
                "properties": {"road_ref": "R-WEST", "name": "西侧林荫步廊"},
                "geometry": _line_wgs([(10, 32), (10, 132), (10, 245)]),
            },
            {
                "type": "Feature",
                "properties": {"road_ref": "R-EAST", "name": "东侧生态步廊"},
                "geometry": _line_wgs([(350, 32), (350, 132), (350, 245)]),
            },
        ],
        "buildings": [
            {
                "type": "Feature",
                "properties": {"building_id": "B-01", "name": "历史四合院保护建筑"},
                "geometry": _courtyard_wgs(35, 55, 95, 105, 52, 68, 78, 92),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "B-02", "name": "传统沿街修缮建筑"},
                "geometry": _rect_wgs(108, 55, 152, 105),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "B-03", "name": "工业遗产改造工坊"},
                "geometry": _rect_wgs(35, 160, 145, 220),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "B-04", "name": "功能置换综合体"},
                "geometry": _rect_wgs(210, 160, 320, 225),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "B-05", "name": "危旧拆除新建地块楼"},
                "geometry": _rect_wgs(210, 55, 268, 108),
            },
            {
                "type": "Feature",
                "properties": {"building_id": "B-06", "name": "滨水口袋微更新驿站"},
                "geometry": _rect_wgs(282, 55, 328, 105),
            },
        ],
        "anchors": [
            {
                "type": "Feature",
                "properties": {"anchor_id": "ANC-GATE-W", "name": "西门户入口"},
                "geometry": _pt_wgs(8, 132),
            },
            {
                "type": "Feature",
                "properties": {"anchor_id": "ANC-GATE-E", "name": "东门户入口"},
                "geometry": _pt_wgs(352, 132),
            },
            {
                "type": "Feature",
                "properties": {"anchor_id": "ANC-VIEW-S", "name": "滨河观景平台"},
                "geometry": _pt_wgs(180, 28),
            },
            {
                "type": "Feature",
                "properties": {"anchor_id": "ANC-TOWER-N", "name": "北部地标制高点"},
                "geometry": _pt_wgs(265, 232),
            },
        ],
    }


def _svg_layer_ids(svg_bytes: bytes) -> set[str]:
    root = ET.fromstring(svg_bytes)
    ids: set[str] = set()
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "g" and "id" in elem.attrib:
            ids.add(elem.attrib["id"])
    return ids


def test_all_four_diagram_kinds_svg_layers_png_gb45438_and_zero_drift(tmp_path: Path):
    """Compile all 4 diagram kinds and verify XML layered SVG, 300 DPI GB45438 PNG,
    overlay GeoJSON layers, deterministic scale ladder, and zero-drift projected coordinates."""
    basemap = _build_grounded_basemap()
    assert set(ALLOWED_DIAGRAM_KINDS) == {
        "spatial_structure",
        "view_corridor_skyline",
        "slow_mobility_loop",
        "renewal_action_map",
    }
    assert set(ALLOWED_RENEWAL_ACTIONS) == {
        "preserve",
        "repair",
        "renovate",
        "replace",
        "demolish_rebuild",
        "micro_renewal",
    }

    cases: list[tuple[str, str, dict[str, Any], set[str]]] = [
        (
            "spatial_structure",
            "片区空间结构意向图（一轴两带多节点）",
            {
                "axes": [
                    {
                        "id": "AX-MAIN",
                        "label": "东西城市发展主轴",
                        "road_refs": ["R-MAIN"],
                        "style": "primary",
                    },
                    {
                        "id": "AX-RIVER",
                        "label": "滨水生态活力带",
                        "road_refs": ["R-RIVER"],
                        "style": "green_belt",
                    },
                    {
                        "id": "AX-CULTURE",
                        "label": "南北文脉串联轴",
                        "refs": ["ANC-VIEW-S", "P-SW", "P-NW"],
                        "style": "secondary",
                    },
                ],
                "cores": [
                    {"id": "CORE-1", "label": "文创核心节点", "ref": "P-NW", "tier": "primary"},
                    {"id": "CORE-2", "label": "滨水公共节点", "ref": "P-SE", "tier": "secondary", "radius_m": 28.0},
                ],
                "clusters": [
                    {"id": "CL-NORTH", "label": "北部创新复合片区", "member_refs": ["P-NW", "P-NE"]},
                    {"id": "CL-SOUTH", "label": "南部历史滨水片区", "member_refs": ["P-SW", "P-SE"]},
                ],
                "gateways": [
                    {"id": "GW-W", "label": "西侧形象门户", "ref": "ANC-GATE-W"},
                    {"id": "GW-E", "label": "东侧生态门户", "ref": "ANC-GATE-E"},
                ],
            },
            {"diagram_axis", "diagram_core", "diagram_cluster", "diagram_gateway"},
        ),
        (
            "view_corridor_skyline",
            "滨水视线通廊与天际线控制图",
            {
                "corridors": [
                    {
                        "id": "VC-01",
                        "label": "滨河—地标主视线通廊",
                        "from_ref": "ANC-VIEW-S",
                        "to_ref": "ANC-TOWER-N",
                        "spread_deg": 24.0,
                        "kind": "view",
                    },
                    {
                        "id": "VC-02",
                        "label": "历史街区观景视廊",
                        "from_ref": "ANC-GATE-W",
                        "to_ref": "B-01",
                        "spread_deg": 18.0,
                        "kind": "view",
                    },
                ],
                "cores": [
                    {"id": "CORE-LM", "label": "地标天际线控制核", "ref": "ANC-TOWER-N", "tier": "primary"},
                ],
            },
            {"diagram_corridor", "diagram_core"},
        ),
        (
            "slow_mobility_loop",
            "慢行绿道与公共空间环网图",
            {
                "corridors": [
                    {
                        "id": "LOOP-01",
                        "label": "滨水—林荫慢行闭环",
                        "road_refs": ["R-RIVER", "R-EAST", "R-MAIN", "R-WEST"],
                        "kind": "slow_loop",
                    },
                ],
                "axes": [
                    {
                        "id": "AX-GREEN",
                        "label": "南北慢行渗透廊道",
                        "road_refs": ["R-CROSS"],
                        "style": "green_belt",
                    },
                ],
                "gateways": [
                    {"id": "GW-SLOW-W", "label": "慢行西驿站入口", "ref": "ANC-GATE-W"},
                    {"id": "GW-SLOW-E", "label": "慢行东驿站入口", "ref": "ANC-GATE-E"},
                ],
            },
            {"diagram_corridor", "diagram_axis", "diagram_gateway"},
        ),
        (
            "renewal_action_map",
            "城市更新分类行动图（留改拆微）",
            {
                "action_assignments": [
                    {"ref": "B-01", "action": "preserve", "label": "四合院原真保护"},
                    {"ref": "B-02", "action": "repair", "label": "沿街风貌修缮"},
                    {"ref": "B-03", "action": "renovate", "label": "工坊活化改造"},
                    {"ref": "B-04", "action": "replace", "label": "低效用地功能置换"},
                    {"ref": "B-05", "action": "demolish_rebuild", "label": "危旧建筑拆除新建"},
                    {"ref": "B-06", "action": "micro_renewal", "label": "滨水微更新驿站"},
                ],
                "axes": [
                    {"id": "AX-REN", "label": "更新示范展示轴", "road_refs": ["R-MAIN"], "style": "secondary"},
                ],
            },
            {"diagram_renewal_action", "diagram_axis"},
        ),
    ]

    for kind, title, spec, expected_overlay_layers in cases:
        layout_id = f"sdiag_{kind}"
        res = compile_spatial_structure_diagram(
            diagram_kind=kind,
            title=title,
            spec=spec,
            basemap=basemap,
            project_dir=tmp_path,
            project_id="proj_l6e_test",
            layout_id=layout_id,
            analysis_crs="EPSG:32648",
            origin="ai",
            write_artifacts=True,
        )

        # 1. Status, rev, JSON serializability & deterministic scale ladder
        assert res["status"] == "ok", f"{kind} failed: {res}"
        assert res["reason_code"] == "OK"
        assert res["operator_rev"] == STRUCTURE_DIAGRAM_REV
        assert res["diagram_kind"] == kind
        assert res["analysis_crs"] == "EPSG:32648"
        assert res["scale_denominator"] in SCALE_LADDER
        assert res["scale_label"] == f"1:{res['scale_denominator']}"
        assert res["unresolved_refs"] == []
        assert res["missing_inputs"] == []
        # Strict JSON serializability with allow_nan=False
        serialized = json.dumps(res, ensure_ascii=False, allow_nan=False)
        assert len(serialized) > 100

        # 2. Artifact paths strictly under <project_dir>/harness_exports/cartography/
        svg_path = Path(res["svg_path"])
        png_path = Path(res["png_path"])
        expected_dir = tmp_path / "harness_exports" / "cartography"
        assert svg_path == expected_dir / f"{layout_id}.svg"
        assert png_path == expected_dir / f"{layout_id}.png"
        assert svg_path.exists() and svg_path.stat().st_size > 1000
        assert png_path.exists() and png_path.stat().st_size > 5000

        # 3. SVG XML well-formedness, required semantic <g id="..."> layers, basemap palette & GB 45438
        svg_bytes = svg_path.read_bytes()
        assert res["svg_content"] == svg_bytes.decode("utf-8")
        root = ET.fromstring(svg_bytes)
        layer_ids = _svg_layer_ids(svg_bytes)
        for req_layer in REQUIRED_SVG_LAYERS:
            assert req_layer in layer_ids, f"Missing SVG layer <g id='{req_layer}'> in {kind}"

        svg_text = res["svg_content"]
        for expected_hex in ("#E5E7EB", "#CBD5E1", "#BAE6FD", "#D70015"):
            assert expected_hex in svg_text, f"Basemap color {expected_hex} missing in {kind} SVG"
        assert GB45438_STANDARD in svg_text
        assert GB45438_XMP_NS in svg_text
        assert GB45438_EXPLICIT_SHORT in svg_text
        # True 1:1 equal aspect ratio check on SVG projection metadata
        assert float(root.attrib["data-scale-x"]) == pytest.approx(float(root.attrib["data-scale-y"]), rel=1e-9)

        # 4. 300 DPI PNG with GB 45438-2025 metadata
        png_bytes = png_path.read_bytes()
        with Image.open(BytesIO(png_bytes)) as im:
            assert im.format == "PNG"
            w_px, h_px = im.size
            assert w_px >= 1800 and h_px >= 1100
        assert res["artifacts"]["dpi"] == 300
        assert res["artifacts"]["width_px"] == w_px
        assert res["artifacts"]["height_px"] == h_px
        png_meta = read_png_gb45438_metadata(png_bytes)
        assert png_meta is not None
        assert png_meta["standard"] == GB45438_STANDARD
        assert png_meta["ai_generated"] is True
        assert png_meta["Label"] == "1"
        assert png_meta["xmp_present"] is True

        # 5. Overlay GeoJSON layers & zero-drift verification
        overlay = res["overlay_geojson"]
        assert overlay["type"] == "FeatureCollection"
        present_layers = {f["properties"]["layer"] for f in overlay["features"]}
        assert expected_overlay_layers.issubset(present_layers)

        zd = res["zero_drift_verification"]
        assert zd["raw_coords_rejected"] is True
        assert zd["all_elements_grounded"] is True
        assert zd["max_anchor_drift_m"] == 0.0

        # Exact metric coordinate checks against grounded UTM 48N truth
        bm_bounds = res["metric_bounds"]["basemap"]
        assert bm_bounds[0] == pytest.approx(_ORIGIN_X + 0.0, abs=0.05)
        assert bm_bounds[1] == pytest.approx(_ORIGIN_Y + 0.0, abs=0.05)
        assert bm_bounds[2] == pytest.approx(_ORIGIN_X + 360.0, abs=0.05)
        assert bm_bounds[3] == pytest.approx(_ORIGIN_Y + 260.0, abs=0.05)

        if kind == "spatial_structure":
            # Core P-NW center must match exact centroid of rect(20, 145, 165, 240) = (92.5, 192.5)
            core_nw = next(c for c in res["elements"]["cores"] if c["id"] == "CORE-1")
            assert core_nw["center_xy"][0] == pytest.approx(_ORIGIN_X + 92.5, abs=0.02)
            assert core_nw["center_xy"][1] == pytest.approx(_ORIGIN_Y + 192.5, abs=0.02)
            # Axis R-MAIN endpoints must match (0, 132) -> (360, 132)
            ax_main = next(a for a in res["elements"]["axes"] if a["id"] == "AX-MAIN")
            assert ax_main["start_xy"][0] == pytest.approx(_ORIGIN_X + 0.0, abs=0.02)
            assert ax_main["start_xy"][1] == pytest.approx(_ORIGIN_Y + 132.0, abs=0.02)
            assert ax_main["end_xy"][0] == pytest.approx(_ORIGIN_X + 360.0, abs=0.02)
            assert ax_main["end_xy"][1] == pytest.approx(_ORIGIN_Y + 132.0, abs=0.02)
            assert ax_main["length_m"] == pytest.approx(360.0, abs=0.05)

        if kind == "view_corridor_skyline":
            vc1 = next(c for c in res["elements"]["corridors"] if c["id"] == "VC-01")
            assert vc1["from_xy"][0] == pytest.approx(_ORIGIN_X + 180.0, abs=0.02)
            assert vc1["from_xy"][1] == pytest.approx(_ORIGIN_Y + 28.0, abs=0.02)
            assert vc1["to_xy"][0] == pytest.approx(_ORIGIN_X + 265.0, abs=0.02)
            assert vc1["to_xy"][1] == pytest.approx(_ORIGIN_Y + 232.0, abs=0.02)
            assert vc1["spread_deg"] == pytest.approx(24.0, abs=1e-6)

        if kind == "renewal_action_map":
            assert len(res["elements"]["action_assignments"]) == 6
            actions_seen = {a["action"] for a in res["elements"]["action_assignments"]}
            assert actions_seen == set(ALLOWED_RENEWAL_ACTIONS)


@pytest.mark.parametrize(
    "bad_spec",
    [
        {"axes": [{"label": "非法轴", "coordinates": [[104.08, 30.67], [104.09, 30.68]]}]},
        {"axes": [{"label": "非法轴", "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}}]},
        {"axes": [{"label": "非法轴", "geom": "LINESTRING(0 0, 1 1)"}]},
        {"axes": [{"label": "非法轴", "meta": {"coords": [[104.08, 30.67], [104.09, 30.68]]}}]},
        {"cores": [{"label": "非法核", "ref": "P-NW", "lon": 104.08, "lat": 30.67}]},
        {"cores": [{"label": "非法核", "ref": "P-NW", "lng": 104.08}]},
        {"cores": [{"label": "非法核", "ref": "P-NW", "longitude": 104.08}]},
        {"cores": [{"label": "非法核", "ref": "P-NW", "latitude": 30.67}]},
        {"cores": [{"label": "非法核", "ref": "P-NW", "x": 412000.0, "y": 3393000.0}]},
        {"cores": [{"label": "非法核", "point": [104.08, 30.67]}]},
        {"clusters": [{"label": "非法团", "points": [[104.08, 30.67], [104.09, 30.68]]}]},
        {"clusters": [{"label": "非法团", "polygon": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}]},
        {"corridors": [{"label": "非法廊", "linestring": [[0, 0], [1, 1]]}]},
        {"corridors": [{"label": "非法廊", "bbox": [104.0, 30.6, 104.1, 30.7]}]},
        {"gateways": [{"label": "非法门户", "wkt": "POINT (104.08 30.67)"}]},
        {"action_assignments": [{"ref": "B-01", "action": "preserve", "geojson": {"type": "Point"}}]},
        # Case-insensitive key bypass attempt
        {"cores": [{"label": "大小写绕过", "ref": "P-NW", "Coordinates": [104.08, 30.67]}]},
        # Sneaky raw coordinate arrays disguised under non-forbidden keys
        {"axes": [{"label": "数组伪装", "refs": [[104.08, 30.67], [104.09, 30.68]]}]},
        {"cores": [{"label": "点数组伪装", "ref": [104.08, 30.67]}]},
        {"axes": [{"label": "自定义路径伪装", "road_refs": ["R-MAIN"], "polyline": [[104.08, 30.67], [104.09, 30.68]]}]},
        # WKT disguised inside a ref string
        {"cores": [{"label": "WKT伪装", "ref": "POINT (104.08 30.67)"}]},
        # Bracketed coordinate string, JSON-stringified GeoJSON, 4-element bbox array, NaN coord pair
        {"cores": [{"label": "括号坐标伪装", "ref": "[104.08, 30.67]"}]},
        {"cores": [{"label": "JSON伪装", "ref": '{"type":"Point","coordinates":[104.08,30.67]}'}]},
        {"clusters": [{"label": "BBOX伪装", "member_refs": ["P-NW"], "extent": [104.0, 30.6, 104.1, 30.7]}]},
        {"axes": [{"label": "NaN坐标伪装", "road_refs": ["R-MAIN"], "trace": [[float("nan"), 30.67]]}]},
    ],
)
def test_adversarial_raw_coordinate_injection_rejected_with_contract_error(
    bad_spec: dict[str, Any], tmp_path: Path
):
    """C2 hard guard: any raw coordinate injection key or numeric coordinate array anywhere in
    the semantic spec MUST raise ContractError('RAW_COORDINATES_FORBIDDEN: ...') and write 0 files."""
    with pytest.raises(ContractError) as exc_direct:
        assert_semantic_spec_no_raw_coords(bad_spec)
    assert isinstance(exc_direct.value, ValueError)
    assert "RAW_COORDINATES_FORBIDDEN" in str(exc_direct.value)

    basemap = _build_grounded_basemap()
    with pytest.raises(ContractError) as exc_compile:
        compile_spatial_structure_diagram(
            diagram_kind="spatial_structure",
            title="对抗测试",
            spec=bad_spec,
            basemap=basemap,
            project_dir=tmp_path,
            project_id="proj_adv",
            write_artifacts=True,
        )
    assert "RAW_COORDINATES_FORBIDDEN" in str(exc_compile.value)
    assert not (tmp_path / "harness_exports").exists()


def test_unresolved_semantic_refs_and_missing_basemap_c3_honesty(tmp_path: Path):
    """C3 honesty: missing basemap, unresolved semantic refs, and empty spec MUST return
    status='insufficient_data' without writing any artifact files or inventing coordinates."""
    basemap = _build_grounded_basemap()

    # 1. Missing basemap geometries
    res_no_bm = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="无底图测试",
        spec={"cores": [{"label": "中心", "ref": "P-NW"}]},
        basemap={},
        project_dir=tmp_path,
        project_id="proj_c3",
        write_artifacts=True,
    )
    assert res_no_bm["status"] == "insufficient_data"
    assert res_no_bm["reason_code"] == "MISSING_BASEMAP_GEOMETRIES"
    assert "basemap" in res_no_bm["missing_inputs"]
    assert res_no_bm["svg_path"] is None and res_no_bm["png_path"] is None
    assert not (tmp_path / "harness_exports").exists()

    # 2. Unresolved semantic refs under strict_refs=True (default)
    res_unres = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="缺失引用测试",
        spec={
            "axes": [{"label": "主轴", "road_refs": ["R-MAIN", "R-GHOST-99"]}],
            "cores": [{"label": "虚构核", "ref": "P-NONEXISTENT"}],
        },
        basemap=basemap,
        project_dir=tmp_path,
        project_id="proj_c3",
        strict_refs=True,
        write_artifacts=True,
    )
    assert res_unres["status"] == "insufficient_data"
    assert res_unres["reason_code"] == "UNRESOLVED_SEMANTIC_REFS"
    assert "R-GHOST-99" in res_unres["unresolved_refs"]
    assert "P-NONEXISTENT" in res_unres["unresolved_refs"]
    assert set(res_unres["unresolved_refs"]).issubset(set(res_unres["missing_inputs"]))
    assert res_unres["svg_path"] is None and res_unres["png_path"] is None
    assert not (tmp_path / "harness_exports").exists()

    # 3. Unresolved semantic refs when ALL elements fail even with strict_refs=False
    res_all_fail = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="全部失效引用",
        spec={"cores": [{"label": "幽灵节点", "ref": "GHOST-ONLY"}]},
        basemap=basemap,
        project_dir=tmp_path,
        project_id="proj_c3",
        strict_refs=False,
        write_artifacts=True,
    )
    assert res_all_fail["status"] == "insufficient_data"
    assert res_all_fail["reason_code"] == "UNRESOLVED_SEMANTIC_REFS"
    assert res_all_fail["unresolved_refs"] == ["GHOST-ONLY"]
    assert not (tmp_path / "harness_exports").exists()

    # 4. Partial unresolved refs with strict_refs=False compiles ONLY grounded elements
    res_partial = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="部分可解析",
        spec={
            "cores": [
                {"id": "C-REAL", "label": "真实核", "ref": "P-NW"},
                {"id": "C-FAKE", "label": "虚构核", "ref": "P-FAKE"},
            ],
        },
        basemap=basemap,
        project_dir=tmp_path,
        project_id="proj_c3",
        strict_refs=False,
        write_artifacts=False,
    )
    assert res_partial["status"] == "ok"
    assert res_partial["unresolved_refs"] == ["P-FAKE"]
    assert len(res_partial["elements"]["cores"]) == 1
    assert res_partial["elements"]["cores"][0]["id"] == "C-REAL"
    assert res_partial["zero_drift_verification"]["all_elements_grounded"] is False

    # 5. Empty semantic spec
    res_empty = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="空图谱",
        spec={},
        basemap=basemap,
        project_dir=tmp_path,
        project_id="proj_c3",
        write_artifacts=True,
    )
    assert res_empty["status"] == "insufficient_data"
    assert res_empty["reason_code"] == "EMPTY_DIAGRAM_SPEC"
    assert not (tmp_path / "harness_exports").exists()

    # 6. Ref-less element under strict_refs=True -> UNRESOLVED_SEMANTIC_REFS
    res_refless = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="缺引用键测试",
        spec={"cores": [{"id": "C-NOREF", "label": "缺引用核"}]},
        basemap=basemap,
        project_dir=tmp_path,
        project_id="proj_c3",
        strict_refs=True,
        write_artifacts=True,
    )
    assert res_refless["status"] == "insufficient_data"
    assert res_refless["reason_code"] == "UNRESOLVED_SEMANTIC_REFS"
    assert "C-NOREF:<missing_ref>" in res_refless["unresolved_refs"]
    assert not (tmp_path / "harness_exports").exists()


def test_cgcs2000_auto_projection_closed_slow_loop_and_xml_escaping():
    """Verify CGCS2000 (EPSG:4490 -> EPSG:4544) auto metric projection, closed point-based
    slow_loop corridor, and safe XML escaping of special characters in title/labels."""
    basemap = _build_grounded_basemap()
    res = compile_spatial_structure_diagram(
        diagram_kind="slow_mobility_loop",
        title='A&B <慢行> "环网" \'试点\'',
        spec={
            "corridors": [
                {
                    "id": "LOOP-CLOSED",
                    "label": "四地块闭环 & 绿道 <1>",
                    "from_ref": "P-NW",
                    "via_refs": ["P-NE", "P-SE", "P-SW"],
                    "to_ref": "P-NW",
                    "kind": "slow_loop",
                }
            ]
        },
        basemap=basemap,
        crs="EPSG:4490",
        analysis_crs="auto",
        write_artifacts=False,
    )
    assert res["status"] == "ok"
    assert res["analysis_crs"] == "EPSG:4544"
    assert res["zero_drift_verification"]["max_anchor_drift_m"] == 0.0
    assert res["elements"]["corridors"][0]["length_m"] > 300.0
    # Strict XML parse succeeds despite <&>"' characters in title and labels
    root = ET.fromstring(res["svg_content"].encode("utf-8"))
    assert root.attrib["data-crs"] == "EPSG:4544"


def test_human_origin_explicit_scale_no_write_and_path_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify human origin GB45438 labeling, explicit scale_denominator, write_artifacts=False
    in-memory PNG/SVG return, invalid parameter rejection, and pre-mkdir path safety."""
    basemap = _build_grounded_basemap()

    # 1. Human origin + explicit scale_denominator + write_artifacts=False
    res = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="人工参数编绘空间结构图",
        spec={"cores": [{"label": "主核心", "ref": "P-NW", "tier": "primary"}]},
        basemap=basemap,
        project_dir=None,
        project_id="proj_human",
        scale_denominator=2000,
        origin="human",
        write_artifacts=False,
    )
    assert res["status"] == "ok"
    assert res["scale_denominator"] == 2000
    assert res["scale_label"] == "1:2000"
    assert res["svg_path"] is None
    assert res["png_path"] is None
    assert GB45438_HUMAN_SHORT in res["svg_content"]
    assert "1:2000" in res["svg_content"]
    assert isinstance(res["png_base64"], str) and len(res["png_base64"]) > 1000
    png_bytes = base64.b64decode(res["png_base64"])
    png_meta = read_png_gb45438_metadata(png_bytes)
    assert png_meta is not None
    assert png_meta["ai_generated"] is False
    assert png_meta["Label"] == "0"
    json.dumps(res, ensure_ascii=False, allow_nan=False)

    # 2. Invalid parameters raise ValueError
    with pytest.raises(ValueError):
        compile_spatial_structure_diagram(
            diagram_kind="unknown_diagram_type",
            title="bad",
            spec={"cores": [{"label": "x", "ref": "P-NW"}]},
            basemap=basemap,
            write_artifacts=False,
        )
    with pytest.raises(ValueError):
        compile_spatial_structure_diagram(
            diagram_kind="renewal_action_map",
            title="bad action",
            spec={"action_assignments": [{"ref": "B-01", "action": "bulldoze_all"}]},
            basemap=basemap,
            write_artifacts=False,
        )
    for bad_scale in (0, -1000, True, 1234):
        with pytest.raises(ValueError):
            compile_spatial_structure_diagram(
                diagram_kind="spatial_structure",
                title="bad scale",
                spec={"cores": [{"label": "x", "ref": "P-NW"}]},
                basemap=basemap,
                scale_denominator=bad_scale,  # type: ignore[arg-type]
                write_artifacts=False,
            )

    # 3. Pre-mkdir path validation: relative project_dir must raise ValueError WITHOUT creating directory
    monkeypatch.chdir(tmp_path)
    rel_dir = Path("stray_cartography_rel_dir")
    assert not rel_dir.exists()
    with pytest.raises(ValueError):
        compile_spatial_structure_diagram(
            diagram_kind="spatial_structure",
            title="相对路径拦截",
            spec={"cores": [{"label": "主核", "ref": "P-NW"}]},
            basemap=basemap,
            project_dir=rel_dir,
            project_id="proj_rel",
            write_artifacts=True,
        )
    assert not rel_dir.exists()


def test_structure_diagram_store_crud_409_400_corrupt_json_and_ro_immutability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """StructureDiagramStore persists strictly in harness-proposals.duckdb, validates _db_path
    before mkdir, enforces 409 duplicate layout_id & 400 strict limit checks, safely decodes
    corrupt JSON, and guarantees 0-byte SHA-256 read-only immutability."""
    project_id = "proj_l6e_store"
    store = StructureDiagramStore(tmp_path, project_id)
    db_file = tmp_path / "harness-proposals.duckdb"
    ws_file = tmp_path / "workspace.duckdb"

    # 1. Reads before DB exists must return empty/None and NOT create any file
    assert store.list_layouts() == []
    assert store.get_layout("sdiag_missing") is None
    assert store.get_latest_layout() is None
    assert not db_file.exists()
    assert not ws_file.exists()

    # 2. Compile & persist two diagrams of distinct kinds
    basemap = _build_grounded_basemap()
    spec1 = {"cores": [{"id": "C1", "label": "主核心", "ref": "P-NW"}]}
    res1 = compile_spatial_structure_diagram(
        diagram_kind="spatial_structure",
        title="空间结构图 V1",
        spec=spec1,
        basemap=basemap,
        project_dir=tmp_path,
        project_id=project_id,
        layout_id="sdiag_v1",
        analysis_crs="EPSG:32648",
    )
    saved1 = store.save_layout(
        layout_id="sdiag_v1",
        diagram_kind="spatial_structure",
        title="空间结构图 V1",
        spec=spec1,
        result=res1,
        svg_path=res1["svg_path"],
        png_path=res1["png_path"],
        project_version=5,
        note="初稿结构意向",
    )
    assert saved1["layout_id"] == "sdiag_v1"
    assert saved1["diagram_kind"] == "spatial_structure"
    assert saved1["status"] == "ok"
    assert db_file.exists()
    assert not ws_file.exists()

    spec2 = {"action_assignments": [{"ref": "B-01", "action": "preserve"}]}
    res2 = compile_spatial_structure_diagram(
        diagram_kind="renewal_action_map",
        title="更新行动图 V1",
        spec=spec2,
        basemap=basemap,
        project_dir=tmp_path,
        project_id=project_id,
        layout_id="sdiag_renew_v1",
        analysis_crs="EPSG:32648",
    )
    saved2 = store.save_layout(
        layout_id="sdiag_renew_v1",
        diagram_kind="renewal_action_map",
        title="更新行动图 V1",
        spec=spec2,
        result=res2,
        svg_path=res2["svg_path"],
        png_path=res2["png_path"],
    )
    assert saved2["diagram_kind"] == "renewal_action_map"

    # 3. Duplicate layout_id raises StoreError(..., 409)
    with pytest.raises(StoreError) as exc_dup:
        store.save_layout(
            layout_id="sdiag_v1",
            diagram_kind="spatial_structure",
            title="重复ID",
            spec=spec1,
            result=res1,
        )
    assert exc_dup.value.code == "DUPLICATE_LAYOUT_ID"
    assert exc_dup.value.status_code == 409

    # Invalid diagram_kind / project_version rejected with 400
    with pytest.raises(StoreError) as exc_kind:
        store.save_layout(
            diagram_kind="invalid_kind",
            title="坏类型",
            spec={},
            result=res1,
        )
    assert exc_kind.value.status_code == 400

    for bad_pv in (True, -1, 2**63):
        with pytest.raises(StoreError) as exc_pv:
            store.save_layout(
                diagram_kind="spatial_structure",
                title="坏版本",
                spec=spec1,
                result=res1,
                project_version=bad_pv,  # type: ignore[arg-type]
            )
        assert exc_pv.value.status_code == 400

    # 4. Read-only immutability: SHA-256 unchanged across get/list/get_latest
    before_sha = _file_sha256(db_file)

    got = store.get_layout("sdiag_v1")
    assert got is not None
    assert got["layout_id"] == "sdiag_v1"
    assert got["spec"] == spec1
    assert got["result"]["scale_denominator"] in SCALE_LADDER
    assert got["svg_path"] == res1["svg_path"]
    assert got["png_path"] == res1["png_path"]

    all_rows = store.list_layouts(limit="10")  # type: ignore[arg-type]
    assert len(all_rows) == 2
    assert [r["layout_id"] for r in all_rows] == ["sdiag_renew_v1", "sdiag_v1"]

    struct_only = store.list_layouts(diagram_kind="spatial_structure", limit=10)
    assert [r["layout_id"] for r in struct_only] == ["sdiag_v1"]

    latest_any = store.get_latest_layout()
    assert latest_any is not None and latest_any["layout_id"] == "sdiag_renew_v1"
    latest_struct = store.get_latest_layout(diagram_kind="spatial_structure")
    assert latest_struct is not None and latest_struct["layout_id"] == "sdiag_v1"

    assert _file_sha256(db_file) == before_sha

    # 5. Corrupt JSON in DuckDB safely decoded without crashing & 0-byte RO unchanged
    con = duckdb.connect(str(db_file))
    try:
        con.execute(
            "UPDATE structure_diagram_layouts SET spec_json = '{corrupt', result_json = '[bad-list]' "
            "WHERE layout_id = 'sdiag_v1'"
        )
    finally:
        con.close()

    corrupt_sha = _file_sha256(db_file)
    got_corrupt = store.get_layout("sdiag_v1")
    assert got_corrupt is not None
    assert got_corrupt["spec"] == {}
    assert got_corrupt["result"] == {}
    listed_after_corrupt = store.list_layouts(limit=10)
    assert len(listed_after_corrupt) == 2
    assert _file_sha256(db_file) == corrupt_sha

    # 6. Strict limit validation rejects non-ASCII digits, NaN, Inf, bool, float, <= 0, None with 400
    for bad_limit in (float("nan"), float("inf"), "abc", "²", "-5", "10.0", 1.5, True, False, 0, -3, None):
        with pytest.raises(StoreError) as exc_lim:
            store.list_layouts(limit=bad_limit)  # type: ignore[arg-type]
        assert exc_lim.value.code == "INVALID_LIMIT"
        assert exc_lim.value.status_code == 400

    # 7. Project isolation & pre-existing DB without table stay 0-byte unchanged
    other_proj = StructureDiagramStore(tmp_path, "proj_other_isolated")
    iso_sha = _file_sha256(db_file)
    assert other_proj.list_layouts() == []
    assert other_proj.get_layout("sdiag_v1") is None
    assert other_proj.get_latest_layout() is None
    assert _file_sha256(db_file) == iso_sha

    bare_dir = tmp_path / "bare_proj"
    bare_dir.mkdir()
    bare_db = bare_dir / "harness-proposals.duckdb"
    con2 = duckdb.connect(str(bare_db))
    try:
        con2.execute("CREATE TABLE unrelated_tbl (id INT)")
    finally:
        con2.close()
    bare_sha = _file_sha256(bare_db)
    bare_store = StructureDiagramStore(bare_dir, "proj_bare")
    assert bare_store.list_layouts() == []
    assert bare_store.get_layout("sdiag_any") is None
    assert bare_store.get_latest_layout() is None
    assert _file_sha256(bare_db) == bare_sha

    # 8. Store validates _db_path BEFORE mkdir (relative folder does not create stray directory)
    monkeypatch.chdir(tmp_path)
    stray_dir = Path("stray_store_rel_dir")
    assert not stray_dir.exists()
    rel_store = StructureDiagramStore(stray_dir, "proj_rel")
    with pytest.raises(ValueError):
        rel_store.save_layout(
            layout_id="sdiag_rel_01",
            diagram_kind="spatial_structure",
            title="相对路径",
            spec=spec1,
            result=res1,
        )
    assert not stray_dir.exists()
