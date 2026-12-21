"""Consolidated 36-Invariant Offline Regression Suite for UltimateDESIGN Harness SP4 (S6 Delivery & Compliance).

Covers >= 32 distinct system invariants across SP1–SP4:
  [01-04] Coordinate offset / axis-swap / CGCS2000 zone resolution (4490, 3-deg, 6-deg, invalid rejection)
  [05-10] stable_uid 6-class mutation stability (rename, reorder, attribute edit, vertex tweak, split, delete)
  [11-12] Anchor unverified degradation & field-backfill staleness cascade
  [13-15] Bounded <=2-round repair anti-oscillation, zero-coordinate AI rejection, missing denominator != 0
  [16-20] CGCS2000 transactional vector export + GDAL/OGR roundtrip (GPKG, GeoJSON, SHP ZIP, DXF, 6-deg zone)
  [21-25] GB 45438-2025 explicit + implicit labeling on PNG, SVG, PDF, DOCX, and GeoJSON/text
  [26-28] Verifier 5 placeholder lock (raw numbers blocked, unknown placeholder blocked, None -> 数据不足)
  [29-34] Camera parity check (aligned overlay vs forced side-by-side downgrade across center/zoom/pitch/bearing/fov/size)
  [35-36] Stage 11 ledger diff preserves manual defaults, 3-way confirmation + 409 optimistic lock + HTTP integration + 10.2 offline benchmark
"""
from __future__ import annotations

import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import tempfile
from unittest.mock import patch
import zipfile

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pyogrio
from pyproj import Transformer
import pytest

from desktop.backend.harness_r0 import s1 as r0_s1, scope as r0_scope
from desktop.backend.harness_r0.contracts import ContractError
from desktop.backend.harness_s4.engine import (
    MassingStudyStore,
    evaluate_massing_variant,
    repair_massing_variant,
    sanitize_massing_params,
)
from desktop.backend.harness_s6.camera_compare import compare_camera_params, compose_camera_comparison_png
from desktop.backend.harness_s6.cartography import MAX_BOARD_PIXELS, render_thematic_board
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_TEXT,
    GB45438_STANDARD,
    build_gb45438_metadata,
    read_png_gb45438_metadata,
    resolve_cgcs2000_crs,
)
from desktop.backend.harness_s6.narrative_v5 import build_narrative_docx, verify_and_fill_narrative
from desktop.backend.harness_s6.vector_export import export_vector_cgcs2000
from desktop.backend.harness_sp1.drafts import extract_project_draft
from desktop.backend.harness_sp1.spatial_ops import run_spatial_op
from desktop.backend.harness_sp1.store import ProposalTreeStore, WorkingAnchorStore
from desktop.backend.harness_sp2.evidence_loop import FieldEvidenceStore
from desktop.backend.harness_sp2.rules_engine import verify_and_filter_commentary
from desktop.backend.routers import harness_s6 as s6_api
from scripts.eval_harness_models import run_benchmark
from src.core import runtime_adapter, spatial_engine_v2 as spatial

PID = "sp4_s6_site"
PARCEL_FC = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "id": "plot_101",
            "properties": {"feature_ref": "plot_101", "kind": "boundary", "name": "核心更新地块"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[104.082, 30.669], [104.0832, 30.669], [104.0832, 30.6699], [104.082, 30.6699], [104.082, 30.669]]],
            },
        },
        {
            "type": "Feature",
            "id": "mass_a_1",
            "properties": {"feature_ref": "mass_a_1", "op": "massing", "height_m": 21.6, "floors": 6},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[104.0822, 30.6692], [104.0829, 30.6692], [104.0829, 30.6697], [104.0822, 30.6697], [104.0822, 30.6692]]],
            },
        },
    ],
}
BASE_CAM = {"center": [104.0826, 30.6695], "zoom": 16.5, "pitch": 45.0, "bearing": -20.0, "fov": 45.0, "width": 640, "height": 480}


def _tiny_png(color=(230, 236, 244)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (120, 90), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_source_feature(ref: str, kind: str, geom: dict, *, name: str = "地块", business_id: bool = True, **extra) -> dict:
    return {
        "type": "Feature",
        "id": ref,
        "properties": {
            "feature_ref": ref,
            "layer_id": f"{kind}s",
            "kind": kind,
            "name": name,
            "source_dataset_ref": "cadastre_v1",
            "source_feature_ref": ref,
            "business_id": business_id,
            **extra,
        },
        "geometry": geom,
    }


def _assert_aigc_keys(meta: dict, *, expected_label: str = "1") -> None:
    """Assert GB 45438-2025 mandatory AIGC metadata fields whether nested under `AIGC` or top-level."""
    aigc = meta.get("AIGC") if isinstance(meta.get("AIGC"), dict) else meta
    assert aigc.get("Label") == expected_label, f"Expected AIGC Label={expected_label!r}, got {meta}"
    assert isinstance(aigc.get("ContentProducer"), str) and aigc["ContentProducer"].strip()
    assert isinstance(aigc.get("ProduceID"), str) and aigc["ProduceID"].strip()


# ── [01-04] Coordinate Sanity & CGCS2000 CRS Invariants ──────────────
def test_inv01_axis_swap_and_offset_alert_caught():
    res = run_spatial_op(
        "screen_crs",
        {"features": [{"type": "Feature", "properties": {"id": "p1"}, "geometry": {"type": "Point", "coordinates": [30.67, 104.08]}}]},
        triggered_by="human",
    )
    assert res["status"] == "blocked" and res["reason_code"] == "SUSPECTED_AXIS_SWAP"


def test_inv02_cgcs2000_geographic_4490_resolved():
    assert resolve_cgcs2000_crs(crs_mode="cgcs2000_geo") == "EPSG:4490"


def test_inv03_cgcs2000_3deg_and_6deg_zones_resolved_and_geodetically_accurate():
    # 3-degree zone (unprefixed): Chengdu 104.08E -> CM 105E (zone 35 -> EPSG:4544)
    assert resolve_cgcs2000_crs(crs_mode="cgcs2000_3deg", centroid_lon=104.08, centroid_lat=30.67) == "EPSG:4544"

    # Real 6-degree zone-prefixed CGCS2000 (EPSG:4491..4501): Chengdu/Beijing/Shanghai
    city_cases = [
        ("Chengdu", 104.08, 30.67, "EPSG:4496", 18),
        ("Beijing", 116.40, 39.90, "EPSG:4498", 20),
        ("Shanghai", 121.47, 31.23, "EPSG:4499", 21),
    ]
    for city, lon, lat, expected_epsg, zone_no in city_cases:
        resolved = resolve_cgcs2000_crs(crs_mode="cgcs2000_6deg", centroid_lon=lon, centroid_lat=lat)
        assert resolved == expected_epsg, f"{city}: expected {expected_epsg}, got {resolved}"
        tr = Transformer.from_crs("EPSG:4490", resolved, always_xy=True)
        easting, northing = tr.transform(lon, lat)
        zone_cm_easting = zone_no * 1_000_000 + 500_000
        # Must project within 300 km of the zone central meridian (never shifted ~1,700 km west!)
        assert abs(easting - zone_cm_easting) < 300_000, f"{city} easting {easting} drifted from zone {zone_no} CM {zone_cm_easting}"
        assert 2_000_000 < northing < 6_000_000

    # Eastern-China 3-degree zone-prefixed codes (EPSG:4524..4533) must be accepted explicitly
    for eastern_code in (4524, 4527, 4530, 4533):
        assert resolve_cgcs2000_crs(explicit_epsg=f"EPSG:{eastern_code}") == f"EPSG:{eastern_code}"


def test_inv04_non_cgcs2000_explicit_epsg_rejected():
    with pytest.raises(ValueError):
        resolve_cgcs2000_crs(explicit_epsg="EPSG:3857")


# ── [05-10] Production stable_uid & drafts 6-Class Mutation Invariants ──
def test_inv05_stable_uid_survives_rename_and_rejects_raw_fid(tmp_path, monkeypatch):
    g = PARCEL_FC["features"][0]["geometry"]
    uid_direct = r0_s1.stable_uid("plots", "cadastre_v1", "plot_101", g, "EPSG:4326", unique=True, business_id=True)
    assert uid_direct is not None and uid_direct.startswith("uid_") and len(uid_direct) == 36
    # Never inherit a raw FID when business_id or uniqueness is missing
    assert r0_s1.stable_uid("plots", "cadastre_v1", "plot_101", g, "EPSG:4326", unique=False, business_id=True) is None
    assert r0_s1.stable_uid("plots", "cadastre_v1", "plot_101", g, "EPSG:4326", unique=True, business_id=False) is None

    scope = {"crs": "EPSG:4326"}
    before = r0_s1._bind_sources({"plot_101": _make_source_feature("plot_101", "plot", g, name="核心更新地块")}, scope, "snap_1")
    after = r0_s1._bind_sources({"plot_101": _make_source_feature("plot_101", "plot", g, name="改名后的核心地块")}, scope, "snap_2")
    assert before["plot_101"]["properties"]["stable_uid"] == uid_direct
    assert after["plot_101"]["properties"]["stable_uid"] == uid_direct
    assert after["plot_101"]["properties"]["identity_status"] == "exact"

    # Real harness_sp1/drafts.py building feature_ref also survives hist_name rename
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    pid = "uid_rename_site"
    engine.create_project(pid, name="UID Rename Test", city="成都", clone_default=False)
    engine.switch_project(pid)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", pid)
    db = engine._get_connection(pid)
    try:
        db.execute(
            "INSERT INTO boundary VALUES (1, 'scope', 100000, 104.080, 30.665, 104.090, 30.675, ST_MakeEnvelope(104.080, 30.665, 104.090, 30.675))"
        )
        db.execute(
            "INSERT INTO buildings VALUES (11, 4, 14.0, FALSE, 'normal', '老百货楼', '', 400.0, 104.082, 30.669, 104.083, 30.670, ST_MakeEnvelope(104.082, 30.669, 104.083, 30.670))"
        )
        rev = db.execute("SELECT md5(md5(ST_AsWKB(geom))) FROM boundary").fetchone()[0]
        db.execute("INSERT INTO stage_bus VALUES ('00', 'layer_source_boundary', ?, 0.0)", [json.dumps({"origin": "explicit_import", "count": 1, "revision": rev})])
        d1 = extract_project_draft(engine, pid, rev, 1, engine._project_dir(pid))
        db.execute("UPDATE buildings SET hist_name = '重命名建筑' WHERE bldg_id = 11")
        d2 = extract_project_draft(engine, pid, rev, 2, engine._project_dir(pid))
        assert d1["r0_draft"]["buildings"][0]["feature_ref"] == d2["r0_draft"]["buildings"][0]["feature_ref"]
    finally:
        c = engine._connections.pop(pid, None)
        if c is not None:
            c.close()


def test_inv06_stable_uid_survives_feature_reorder():
    g0, g1 = PARCEL_FC["features"][0]["geometry"], PARCEL_FC["features"][1]["geometry"]
    scope = {"crs": "EPSG:4326"}
    cat_fwd = {
        "plot_101": _make_source_feature("plot_101", "plot", g0),
        "mass_a_1": _make_source_feature("mass_a_1", "building", g1),
    }
    cat_rev = {
        "mass_a_1": _make_source_feature("mass_a_1", "building", g1),
        "plot_101": _make_source_feature("plot_101", "plot", g0),
    }
    bound_fwd = r0_s1._bind_sources(cat_fwd, scope, "snap_1")
    bound_rev = r0_s1._bind_sources(cat_rev, scope, "snap_2")
    assert bound_fwd["plot_101"]["properties"]["stable_uid"] == bound_rev["plot_101"]["properties"]["stable_uid"]
    assert bound_fwd["mass_a_1"]["properties"]["stable_uid"] == bound_rev["mass_a_1"]["properties"]["stable_uid"]
    assert bound_fwd["plot_101"]["properties"]["stable_uid"] != bound_fwd["mass_a_1"]["properties"]["stable_uid"]


def test_inv07_stable_uid_survives_non_geometric_attribute_edit_and_ring_reversal():
    g_orig = PARCEL_FC["features"][0]["geometry"]
    g_reversed = {"type": "Polygon", "coordinates": [list(reversed(g_orig["coordinates"][0]))]}
    scope = {"crs": "EPSG:4326"}
    b1 = r0_s1._bind_sources(
        {"plot_101": _make_source_feature("plot_101", "plot", g_orig, name="原名", floors=4, notes="初版")},
        scope, "snap_1",
    )
    b2 = r0_s1._bind_sources(
        {"plot_101": _make_source_feature("plot_101", "plot", g_reversed, name="改名后的地块", floors=6, notes="更新属性")},
        scope, "snap_2",
    )
    assert b1["plot_101"]["properties"]["stable_uid"] is not None
    assert b1["plot_101"]["properties"]["stable_uid"] == b2["plot_101"]["properties"]["stable_uid"]


def test_inv08_stable_uid_changes_on_vertex_tweak():
    g0 = PARCEL_FC["features"][0]["geometry"]
    g1 = json.loads(json.dumps(g0))
    g1["coordinates"][0][1][0] += 0.0001
    uid0 = r0_s1.stable_uid("plots", "cadastre_v1", "plot_101", g0, "EPSG:4326", unique=True, business_id=True)
    uid1 = r0_s1.stable_uid("plots", "cadastre_v1", "plot_101", g1, "EPSG:4326", unique=True, business_id=True)
    assert uid0 is not None and uid1 is not None and uid0 != uid1


def test_inv09_stable_uid_distinguishes_split_parts_and_blocks_duplicate_identity():
    g_orig = PARCEL_FC["features"][0]["geometry"]
    g_left = {"type": "Polygon", "coordinates": [[[104.082, 30.669], [104.0826, 30.669], [104.0826, 30.6699], [104.082, 30.6699], [104.082, 30.669]]]}
    g_right = {"type": "Polygon", "coordinates": [[[104.0826, 30.669], [104.0832, 30.669], [104.0832, 30.6699], [104.0826, 30.6699], [104.0826, 30.669]]]}
    uid_orig = r0_s1.stable_uid("plots", "cadastre_v1", "plot_101", g_orig, "EPSG:4326", unique=True, business_id=True)
    uid_left = r0_s1.stable_uid("plots", "cadastre_v1", "plot_101_L", g_left, "EPSG:4326", unique=True, business_id=True)
    uid_right = r0_s1.stable_uid("plots", "cadastre_v1", "plot_101_R", g_right, "EPSG:4326", unique=True, business_id=True)
    assert all(u is not None for u in (uid_orig, uid_left, uid_right))
    assert len({uid_orig, uid_left, uid_right}) == 3

    # If a messy GIS split accidentally reuses the same source_feature_ref, _bind_sources must NOT silently collide!
    dup_left = _make_source_feature("plot_101_a", "plot", g_left)
    dup_left["properties"]["source_feature_ref"] = "plot_101"
    dup_right = _make_source_feature("plot_101_b", "plot", g_right)
    dup_right["properties"]["source_feature_ref"] = "plot_101"
    bound_dup = r0_s1._bind_sources({"plot_101_a": dup_left, "plot_101_b": dup_right}, {"crs": "EPSG:4326"}, "snap_split")
    assert bound_dup["plot_101_a"]["properties"]["stable_uid"] is None
    assert bound_dup["plot_101_b"]["properties"]["stable_uid"] is None
    assert bound_dup["plot_101_a"]["properties"]["identity_status"] == "snapshot_only"
    assert bound_dup["plot_101_b"]["properties"]["identity_status"] == "snapshot_only"


def test_inv10_stable_uid_detects_deleted_target_in_set_diff():
    g0, g1 = PARCEL_FC["features"][0]["geometry"], PARCEL_FC["features"][1]["geometry"]
    scope = {"crs": "EPSG:4326"}
    before_bound = r0_s1._bind_sources(
        {
            "plot_101": _make_source_feature("plot_101", "plot", g0),
            "mass_a_1": _make_source_feature("mass_a_1", "building", g1),
        },
        scope, "snap_1",
    )
    after_bound = r0_s1._bind_sources(
        {"plot_101": _make_source_feature("plot_101", "plot", g0)},
        scope, "snap_2",
    )
    before_uids = {v["properties"]["stable_uid"] for v in before_bound.values()}
    after_uids = {v["properties"]["stable_uid"] for v in after_bound.values()}
    deleted = before_uids - after_uids
    assert deleted == {before_bound["mass_a_1"]["properties"]["stable_uid"]}


# ── [11-12] Anchor Degradation & Evidence Staleness Invariants ───────
def test_inv11_unverified_anchor_never_auto_upgrades_on_create(tmp_path):
    store = WorkingAnchorStore(tmp_path, PID)
    env = store.create(kind="gate", label="北门", geometry={"type": "Point", "coordinates": [104.082, 30.669]}, properties={"verified": False})
    item = env["items"][0]
    assert item["properties"]["verified"] is False


def test_inv12_field_backfill_marks_prior_proposal_tree_stale(tmp_path):
    tree = ProposalTreeStore(tmp_path, PID)
    node = tree.register_node(skill_id="massing_study", run_ref="s4_r1", title="旧版体块", snapshot_digest="c" * 32)
    bf = FieldEvidenceStore(tmp_path, PID).record_backfill(
        target_ref="plot_101", verification_status="field_verified", notes="补调研更新现状高度",
    )
    assert node["node_id"] in bf["invalidated_tree_node_ids"]
    listed = tree.list_nodes()
    assert listed[0]["stale"] is True and listed[0]["status"] == "stale_needs_recompute"


# ── [13-15] Repair Anti-Oscillation, Zero-Coord AI & Missing != 0 ────
def test_inv13_repair_never_exceeds_2_rounds_and_stops_cleanly():
    cond = {"max_far": 1.0, "min_far": 2.5, "max_height_m": 12.0}
    res = repair_massing_variant(PARCEL_FC["features"][0]["geometry"], {"layout_type": "courtyard", "setback_m": 4.0, "main_floors": 5, "stepped_high_floors": 6}, cond, max_rounds=5)
    assert res["repair_rounds_used"] <= 2 and res["status"] == "blocked"


def test_inv14_ai_massing_params_rejects_coordinates():
    with pytest.raises(ContractError, match="COORDINATES_FORBIDDEN"):
        sanitize_massing_params({"layout_type": "courtyard", "setback_m": 6.0, "geometry": PARCEL_FC["features"][0]["geometry"]})


def test_inv15_missing_demolition_denominator_never_becomes_zero():
    res = evaluate_massing_variant(PARCEL_FC["features"][0]["geometry"], {"layout_type": "row_bars", "setback_m": 6.0, "main_floors": 4, "stepped_high_floors": 4}, {"max_height_m": 24.0})
    assert res["metrics"]["demolition_ratio_pct"] is None and res["metrics"]["demolition_status"] == "insufficient_data"


# ── [16-20] CGCS2000 Transactional Export & GDAL/OGR Roundtrip ───────
def test_inv16_gpkg_cgcs2000_3deg_roundtrip_preserves_count_and_crs():
    payload, fname, _mt, rec = export_vector_cgcs2000(PARCEL_FC, fmt="gpkg", crs_mode="cgcs2000_3deg", project_id=PID)
    assert fname.endswith(".gpkg") and len(payload) > 1000
    assert rec["target_crs"] == "EPSG:4544" and rec["roundtrip"]["passed"] is True and rec["roundtrip"]["actual_count"] == 2


def test_inv17_geojson_cgcs2000_4490_roundtrip_and_metadata():
    payload, fname, _mt, rec = export_vector_cgcs2000(PARCEL_FC, fmt="geojson", crs_mode="cgcs2000_geo", origin="ai", project_id=PID)
    assert fname.endswith(".geojson") and rec["target_crs"] == "EPSG:4490" and rec["roundtrip"]["passed"] is True
    parsed = json.loads(payload.decode("utf-8"))
    assert parsed["metadata"]["gb45438"]["standard"] == GB45438_STANDARD and parsed["metadata"]["gb45438"]["ai_generated"] is True


def test_inv18_shp_zip_cgcs2000_roundtrip_contains_prj_and_license():
    payload, fname, _mt, rec = export_vector_cgcs2000(PARCEL_FC, fmt="shp", crs_mode="cgcs2000_3deg", project_id=PID)
    assert fname.endswith("_shp.zip") and rec["roundtrip"]["passed"] is True
    with zipfile.ZipFile(BytesIO(payload)) as zf:
        names = set(zf.namelist())
        assert any(n.endswith(".shp") for n in names) and any(n.endswith(".prj") for n in names)
        assert "LICENSE_AND_PROVENANCE.json" in names


def test_inv19_dxf_cgcs2000_3deg_gdal_roundtrip():
    payload, fname, mt, rec = export_vector_cgcs2000(PARCEL_FC, fmt="dxf", crs_mode="cgcs2000_3deg", project_id=PID)
    assert fname.endswith("_dxf.zip") and mt == "application/zip"
    assert rec["target_crs"] == "EPSG:4544" and rec["roundtrip"]["passed"] is True
    assert rec["roundtrip"].get("prj_verified") is True
    assert rec.get("dxf_version") == "AC1021" and rec.get("dxf_codepage") == "UTF-8"
    with zipfile.ZipFile(BytesIO(payload)) as zf:
        names = set(zf.namelist())
        dxf_name = next((n for n in names if n.endswith(".dxf")), None)
        prj_name = next((n for n in names if n.endswith(".prj")), None)
        assert dxf_name is not None and prj_name is not None
        assert "LICENSE_AND_PROVENANCE.json" in names
        dxf_bytes = zf.read(dxf_name)
        assert b"SECTION" in dxf_bytes and b"AC1021" in dxf_bytes


def test_inv20_gpkg_cgcs2000_6deg_zone_roundtrip_and_easting_bounds():
    payload, _f, _m, rec = export_vector_cgcs2000(PARCEL_FC, fmt="gpkg", crs_mode="cgcs2000_6deg", project_id=PID)
    assert rec["target_crs"] == "EPSG:4496" and rec["roundtrip"]["passed"] is True
    with tempfile.TemporaryDirectory(prefix="inv20_") as td:
        gpkg_path = Path(td) / "chengdu_6deg.gpkg"
        gpkg_path.write_bytes(payload)
        gdf = pyogrio.read_dataframe(str(gpkg_path))
        cx = float(gdf.geometry.union_all().centroid.x)
        # Zone 18 (CM 105E) zone-prefixed easting MUST sit near 18,500,000 +/- 300,000 m
        assert 18_200_000 < cx < 18_800_000, f"Unexpected Chengdu 6-deg easting: {cx}"

    # Verify Beijing 6-degree zone (EPSG:4498, zone 20) does NOT drift 1,700 km west
    beijing_fc = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "bj_plot_1",
            "properties": {"feature_ref": "bj_plot_1", "name": "北京示范地块"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[116.398, 39.908], [116.402, 39.908], [116.402, 39.911], [116.398, 39.911], [116.398, 39.908]]],
            },
        }],
    }
    bj_payload, _bf, _bm, bj_rec = export_vector_cgcs2000(beijing_fc, fmt="gpkg", crs_mode="cgcs2000_6deg", project_id=PID)
    assert bj_rec["target_crs"] == "EPSG:4498" and bj_rec["roundtrip"]["passed"] is True
    with tempfile.TemporaryDirectory(prefix="inv20_bj_") as td:
        bj_path = Path(td) / "beijing_6deg.gpkg"
        bj_path.write_bytes(bj_payload)
        bj_gdf = pyogrio.read_dataframe(str(bj_path))
        bj_x = float(bj_gdf.geometry.union_all().centroid.x)
        assert 20_200_000 < bj_x < 20_800_000, f"Unexpected Beijing 6-deg easting: {bj_x}"


# ── [21-25] GB 45438-2025 Explicit + Implicit AIGC Labeling & Cartography ─
def test_inv21_thematic_board_png_has_gb45438_aigc_chunk_and_scale():
    raw, meta = render_thematic_board(
        [{"title": "现状", "features": PARCEL_FC}, {"title": "方案 A", "features": PARCEL_FC}],
        title="同视角多图对比板", fmt="png", width_px=1000, height_px=520, dpi=120, origin="ai", project_id=PID,
    )
    assert raw[:8] == b"\x89PNG\r\n\x1a\n" and meta["scale_bar_m"] >= 10
    embedded = read_png_gb45438_metadata(raw)
    assert embedded is not None and embedded["standard"] == GB45438_STANDARD and embedded["ai_generated"] is True
    _assert_aigc_keys(embedded, expected_label="1")
    with Image.open(BytesIO(raw)) as img:
        assert "AIGC" in (img.info or {})
        aigc_chunk = json.loads(str(img.info["AIGC"]))
        _assert_aigc_keys(aigc_chunk, expected_label="1")


def test_inv22_thematic_board_svg_has_gb45438_xml_metadata():
    raw, _ = render_thematic_board([{"title": "方案 A", "features": PARCEL_FC}], fmt="svg", width_px=800, height_px=500, origin="ai")
    txt = raw.decode("utf-8")
    assert "<svg" in txt and 'id="gb45438-2025"' in txt and GB45438_STANDARD in txt


def test_inv23_thematic_board_pdf_has_gb45438_metadata():
    raw, _ = render_thematic_board([{"title": "方案 A", "features": PARCEL_FC}], fmt="pdf", width_px=800, height_px=500, origin="ai")
    assert raw[:5] == b"%PDF-" and b"GB 45438-2025" in raw


def test_inv24_cartography_memory_guardrail_rejects_oversized_canvas():
    with pytest.raises(ValueError, match="内存护栏"):
        render_thematic_board([{"title": "A", "features": PARCEL_FC}], width_px=5000, height_px=4000)


def test_inv25_docx_report_contains_gb45438_explicit_banner_and_implicit_core_props():
    v5 = verify_and_fill_narrative("方案 A 容积率 {{far_a}}，拆除占比 {{demolition_a_pct}}。", {"far_a": 1.68, "demolition_a_pct": None}, origin="ai")
    raw, _ = build_narrative_docx("更新说明书", v5, {"far_a": 1.68, "demolition_a_pct": None}, origin="ai", project_id=PID)
    doc = Document(BytesIO(raw))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert GB45438_EXPLICIT_TEXT in full_text
    assert "1.68" in full_text and "数据不足" in full_text
    assert GB45438_STANDARD in doc.core_properties.keywords
    assert json.loads(doc.core_properties.comments)["ai"] is True


# ── [26-28] Verifier 5 Zero-Contradiction & Hallucination Gate ───────
def test_inv26_verifier5_fills_exact_receipt_numbers_with_zero_contradiction():
    res = verify_and_fill_narrative(
        "本方案容积率为 {{far_a}}，最大建筑高度为 {{max_height_a_m}}。",
        {"far_a": 1.72, "max_height_a_m": 21.6},
        units={"max_height_a_m": "m"},
        origin="ai",
    )
    assert res["audit"]["raw_numbers_blocked"] is False and res["audit"]["contradiction_count"] == 0
    assert "1.72" in res["rendered_body"] and "21.6m" in res["rendered_body"]


def test_inv27_verifier5_blocks_raw_model_numbers_and_unknown_placeholders():
    res = verify_and_fill_narrative(
        "方案容积率达到 3.5 倍且满足 {{invented_metric}}。",
        {"far_a": 1.55},
        origin="ai",
    )
    assert res["audit"]["raw_numbers_blocked"] is True
    assert "invented_metric" in res["audit"]["unknown_placeholders_blocked"]
    assert res["audit"]["fallback_applied"] is True and res["audit"]["post_filter_hallucination_rate"] == 0.0
    assert "3.5" not in res["rendered_body"] and "1.55" in res["rendered_body"]


def test_inv28_verifier5_and_sp2_filter_never_guess_missing_or_fake_refs():
    v5 = verify_and_fill_narrative("拆除占比为 {{demo}}。", {"demo": None}, units={"demo": "%"})
    assert "数据不足" in v5["rendered_body"] and "0%" not in v5["rendered_body"]
    f = verify_and_filter_commentary(
        {"summary": "纯定性复核建议。", "cited_rule_ids": ["R_OK", "R_FAKE"], "cited_clause_ids": ["C_FAKE"]},
        allowed_refs={"R_OK"}, allowed_clauses=set(),
    )
    assert f["cited_rule_ids"] == ["R_OK"] and f["cited_clause_ids"] == [] and f["audit"]["post_filter_hallucination_rate"] == 0.0


# ── [29-34] Camera Parity (Aligned vs 6-Axis Forced Downgrade) ───────
def test_inv29_camera_exact_match_enables_overlay_slider():
    res = compare_camera_params(BASE_CAM, dict(BASE_CAM))
    assert res["aligned"] is True and res["mode"] == "overlay_slider" and res["white_model_pinned"] is True


def test_inv30_camera_center_mismatch_forces_side_by_side():
    rc = {**BASE_CAM, "center": [104.083, 30.6695]}
    res = compare_camera_params(BASE_CAM, rc)
    assert res["aligned"] is False and res["mode"] == "side_by_side_forced" and "center" in res["mismatched_fields"]


def test_inv31_camera_zoom_and_pitch_mismatch_forces_side_by_side():
    rc = {**BASE_CAM, "zoom": 15.0, "pitch": 60.0}
    res = compare_camera_params(BASE_CAM, rc)
    assert res["mode"] == "side_by_side_forced" and {"zoom", "pitch"} <= set(res["mismatched_fields"])


def test_inv32_camera_bearing_and_fov_mismatch_forces_side_by_side():
    rc = {**BASE_CAM, "bearing": 10.0, "fov": 60.0}
    res = compare_camera_params(BASE_CAM, rc)
    assert res["mode"] == "side_by_side_forced" and {"bearing", "fov"} <= set(res["mismatched_fields"])


def test_inv33_camera_canvas_size_mismatch_forces_side_by_side():
    rc = {**BASE_CAM, "width": 1024, "height": 768}
    res = compare_camera_params(BASE_CAM, rc)
    assert res["mode"] == "side_by_side_forced" and "canvas_size" in res["mismatched_fields"]


def test_inv34_camera_composite_png_embeds_gb45438_metadata():
    png, meta = compose_camera_comparison_png(_tiny_png((235, 235, 235)), _tiny_png((180, 210, 240)), BASE_CAM, BASE_CAM, project_id=PID)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and meta["parity"]["aligned"] is True
    embedded = read_png_gb45438_metadata(png)
    assert embedded is not None and embedded["ai_generated"] is True and embedded["standard"] == GB45438_STANDARD


# ── [35-36] Stage 11 Optimistic Lock + HTTP Integration + 10.2 Bench ─
def test_inv35_stage11_diff_preserves_manual_and_optimistic_lock_rejects_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-token")
    monkeypatch.setenv("UD_USER_DATA_DIR", str(tmp_path))
    engine = spatial.SpatialEngineV2(tmp_path / "projects")
    reg = engine._ensure_registry()
    reg["projects"][PID] = {"project_id": PID}
    reg["active_project_id"] = PID
    engine._write_registry(reg)
    folder = engine._project_dir(PID)
    monkeypatch.setattr(r0_scope, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(spatial, "get_spatial_engine_v2", lambda: engine)
    monkeypatch.setattr(runtime_adapter, "_ACTIVE_PROJECT_ID", PID)

    db = engine._get_connection(PID)
    db.execute("""
        CREATE TABLE plots AS
            SELECT 101 AS plot_id, '核心更新地块' AS name, ST_MakeEnvelope(104.082, 30.669, 104.083, 30.670) AS geom
            UNION ALL
            SELECT 102 AS plot_id, '现状保留地块' AS name, ST_MakeEnvelope(104.084, 30.669, 104.085, 30.670) AS geom;
        CREATE TABLE stage_bus(stage_code VARCHAR, key VARCHAR, payload_json VARCHAR, updated_at VARCHAR DEFAULT '2026-12-20T00:00:00Z', PRIMARY KEY (stage_code, key));
    """)
    db.execute(
        "INSERT INTO stage_bus(stage_code, key, payload_json) VALUES ('11', 'phasing_payload', ?)",
        [json.dumps({"project_id": PID, "plots": [{"plot_id": "102", "name": "现状保留地块", "renewal_mode": "人工保留原值", "phase": "远期"}]})],
    )
    MassingStudyStore(folder, PID).save_study(
        parcel_ref="plot_101", parcel_name="核心更新地块", origin="human",
        conditions={"max_far": 2.0}, comparison={"variant_a": {"status": "ok", "params": {"layout_type": "courtyard"}, "metrics": {"far": 1.65}}},
        register_tree=False,
    )

    app = FastAPI()
    app.include_router(s6_api.router)
    try:
        with TestClient(app, headers={"X-UD-Token": "test-token"}) as client:
            diff = client.get("/api/v1/harness-s6/stage11/diff", params={"project_id": PID})
            assert diff.status_code == 200, diff.text
            d = diff.json()
            assert d["suggested_count"] == 1
            assert all(r["default_keep_manual"] is True for r in d["rows"])

            # Missing 3-way confirmation -> 422
            bad_confirm = client.post("/api/v1/harness-s6/stage11/commit", json={
                "project_id": PID, "revision": d["revision"], "target_plot_id": d["target_plot_id"],
                "accepted_edits": [{"plot_id": "101", "name": "核心更新地块", "renewal_mode": "有机更新·局部加建", "phase": "近期"}],
                "human_reviewed": True, "preserve_unselected_manual": True, "confirm_write_stage11": False,
            })
            assert bad_confirm.status_code == 422

            # Stale revision -> 409 optimistic lock rejection
            stale = client.post("/api/v1/harness-s6/stage11/commit", json={
                "project_id": PID, "revision": "0" * 64, "target_plot_id": d["target_plot_id"],
                "accepted_edits": [{"plot_id": "101", "name": "核心更新地块", "renewal_mode": "有机更新·局部加建", "phase": "近期"}],
                "human_reviewed": True, "preserve_unselected_manual": True, "confirm_write_stage11": True,
            })
            assert stale.status_code == 409

            # Valid 3-way confirmed commit updates plot 101 AND preserves plot 102 manual value!
            sug_mode = next(r["harness_suggestion"]["renewal_mode"] for r in d["rows"] if r["plot_id"] == "101")
            assert re.match(r"^[留改拆](?:$|[（(])", sug_mode), f"Stage 11 taxonomy mismatch: {sug_mode}"
            ok = client.post("/api/v1/harness-s6/stage11/commit", json={
                "project_id": PID, "revision": d["revision"], "target_plot_id": d["target_plot_id"],
                "accepted_edits": [{"plot_id": "101", "name": "核心更新地块", "renewal_mode": sug_mode, "phase": "近期"}],
                "human_reviewed": True, "preserve_unselected_manual": True, "confirm_write_stage11": True,
            })
            assert ok.status_code == 200, ok.text
            assert "#/delivery/phasing?highlight_plot=101" in ok.json()["stage11_jump_url"]

            after = client.get("/api/v1/harness-s6/stage11/diff", params={"project_id": PID}).json()
            by_id = {r["plot_id"]: r["ledger_current"] for r in after["rows"]}
            assert by_id["101"]["renewal_mode"] == sug_mode
            assert by_id["102"]["renewal_mode"] == "人工保留原值"

            # Verify HTTP cartography, camera, narrative DOCX, and vector export routes
            b_png = client.post("/api/v1/harness-s6/cartography/export", json={
                "project_id": PID, "panels": [{"title": "现状", "features": PARCEL_FC}], "format": "png", "width_px": 700, "height_px": 450, "origin": "ai",
            })
            assert b_png.status_code == 200 and b_png.headers["x-ud-gb45438-standard"] == GB45438_STANDARD

            cam = client.post("/api/v1/harness-s6/camera-compare", json={
                "project_id": PID,
                "white_camera": BASE_CAM, "render_camera": {**BASE_CAM, "pitch": 60.0},
                "white_model_png_b64": base64.b64encode(_tiny_png()).decode("ascii"),
                "ai_render_png_b64": base64.b64encode(_tiny_png((200, 220, 240))).decode("ascii"),
            })
            assert cam.status_code == 200 and cam.json()["mode"] == "side_by_side_forced"

            docx_res = client.post("/api/v1/harness-s6/narrative/verify", json={
                "project_id": PID, "template_text": "容积率 {{far_a}}。", "metric_receipt": {"far_a": 1.65}, "export_docx": True,
            })
            assert docx_res.status_code == 200 and docx_res.content[:2] == b"PK"

            vec = client.post("/api/v1/harness-s6/vector/export", json={
                "project_id": PID, "features": PARCEL_FC, "format": "gpkg", "crs_mode": "cgcs2000_3deg", "return_receipt_only": True,
            })
            assert vec.status_code == 200 and vec.json()["roundtrip"]["passed"] is True
    finally:
        c = engine._connections.pop(PID, None)
        if c is not None:
            c.close()


def test_inv36_model_benchmark_offline_hits_zero_hallucination_and_zero_guessing():
    rep = run_benchmark("offline")
    assert {"R0", "R1", "S2", "S4", "S5", "S6", "L4_CORE", "L4_PLANNING"} <= set(rep["stages_covered"])
    assert rep["case_count"] >= 10
    assert rep["raw_hallucination_rate"] > 0.0
    assert rep["json_first_pass_rate"] == 1.0
    assert rep["post_filter_hallucination_rate"] == 0.0
    assert rep["contradiction_count"] == 0
    assert rep["insufficient_data_guess_rate"] == 0.0
    assert rep["estimated_cost_cny"] == 0.0
