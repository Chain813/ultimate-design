"""Real-geometry, CityJSON 2.0 Scene IR, trimesh 3D raytrace, and ezdxf bidirectional CAD tests for L5-B.

Covers:
  - Real `SpatialEngineV2` project -> `build_scene_ir_from_project()` -> CityJSON 2.0 metadata,
    CGCS2000 EPSG (4513-4554), local origin `[x0, y0, 0]`, building/parcel/road/green_water objects,
    persistence in `harness-proposals.duckdb`, and 0-byte `workspace.duckdb` SHA-256 immutability.
  - `apply_semantic_edit()` (podium/tower floors, roof_type, setback, material, add_camera,
    remove_proposed_building) -> recomputes FAR/BCR/GFA and bumps `scene_revision`.
  - Real `trimesh` roundtrip: `compile_glb_bytes()` loads via `trimesh.load`, `compile_obj_mtl()`
    has grouped faces & materials, `compile_collada_dae()` is valid XML with `<node>`/`<material>`,
    and `render_scene_preview_png()` emits a valid PNG.
  - True 3D raytrace physics: Beijing (39.9N) vs Guangzhou (23.1N) solar altitude/shadow difference,
    tall south blocker reduces north building 3D sunlight hours, SVF in `(0, 1]`, 3D view-corridor
    detects tall occluder, empty buildings -> `insufficient_data`.
  - Real `ezdxf` bidirectional roundtrip: `export_cad_2d_dxf` + `export_cad_3d_dxf` +
    `build_cad_zip_bundle` -> re-open with `ezdxf` verifying 10 layers, `HATCH`, `DIMENSION`,
    `3DFACE` count > 0, `.prj`, `gb45438_metadata.json`; `import_and_audit_dxf` audits closed vs open
    polylines, flags millimeter magnitude, and cleanly rejects binary `AC1032` DWG headers.
"""
from __future__ import annotations

import io
import json
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
import zipfile

import ezdxf
from PIL import Image
import pytest
import trimesh

from desktop.backend.harness_modeling.cad_dxf import (
    CAD_2D_LAYERS,
    build_cad_zip_bundle,
    export_cad_2d_dxf,
    export_cad_3d_dxf,
    import_and_audit_dxf,
)
from desktop.backend.harness_modeling.mesh_3d import (
    build_trimesh_scene,
    compile_collada_dae,
    compile_glb_bytes,
    compile_obj_mtl,
    raytrace_scene_3d,
    render_scene_preview_png,
)
from desktop.backend.harness_modeling.scene_ir import (
    ALLOWED_ROOF_TYPES,
    SCENE_IR_SCHEMA_VERSION,
    SceneIRError,
    SceneIRStore,
    UrbanDesignSceneIR,
    apply_semantic_edit,
    build_scene_ir_from_geometries,
    build_scene_ir_from_project,
    recompute_scene_metrics,
    scene_ir_to_wgs84_overlay,
)
from src.core import spatial_engine_v2 as spatial_v2

PID = "l5b_scene_ir_site"


def _seed_modeling_project(tmp_path: Path):
    engine = spatial_v2.SpatialEngineV2(tmp_path / "projects")
    engine.create_project(PID, name="L5B三维场景测试工程", city="成都", clone_default=False)
    folder = engine._project_dir(PID)
    db = engine._get_connection(PID)
    engine.ensure_project_initialized(PID)

    db.execute("""
        INSERT INTO boundary(id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES (1, 'L5B研究红线', 400000.0, 104.0800, 30.6660, 104.0860, 30.6720,
                ST_MakeEnvelope(104.0800, 30.6660, 104.0860, 30.6720));

        INSERT INTO plots(plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (201, '核心开发地块A', 15000.0, 104.0815, 30.6680, 104.0830, 30.6692,
             ST_MakeEnvelope(104.0815, 30.6680, 104.0830, 30.6692)),
            (202, '相邻居住地块B', 9000.0, 104.0833, 30.6680, 104.0844, 30.6692,
             ST_MakeEnvelope(104.0833, 30.6680, 104.0844, 30.6692));

        INSERT INTO buildings(bldg_id, floor, height_m, is_historical, prop_style, hist_name, hist_batch, footprint_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 6.0, 20.0, FALSE, 'modern', '', '', 600.0, 104.0817, 30.6682, 104.0821, 30.6685,
             ST_MakeEnvelope(104.0817, 30.6682, 104.0821, 30.6685)),
            (2, 4.0, 14.0, FALSE, 'normal', '', '', 450.0, 104.0835, 30.6683, 104.0839, 30.6686,
             ST_MakeEnvelope(104.0835, 30.6683, 104.0839, 30.6686)),
            (3, 2.0, 7.5, TRUE, 'heritage', '示例院落', '第一批', 250.0, 104.0835, 30.6688, 104.0838, 30.6690,
             ST_MakeEnvelope(104.0835, 30.6688, 104.0838, 30.6690));

        INSERT INTO landuse(lu_id, class_code, lu_type, gb_code, color, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 10, '二类居住用地', 'R2', '#f7e463', 15000.0, 104.0815, 30.6680, 104.0830, 30.6692,
             ST_MakeEnvelope(104.0815, 30.6680, 104.0830, 30.6692)),
            (2, 40, '公园绿地', 'G1', '#4caf50', 4000.0, 104.0822, 30.6695, 104.0832, 30.6700,
             ST_MakeEnvelope(104.0822, 30.6695, 104.0832, 30.6700));

        INSERT INTO roads(road_id, osm_id, name, fclass, level, road_type, length_m, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, 'osm_10', '主干大道', 'secondary', 2, 'urban_road', 450.0, 104.0810, 30.6693, 104.0850, 30.6693,
             ST_GeomFromText('LINESTRING(104.0810 30.6693, 104.0850 30.6693)')),
            (2, 'osm_11', '纵一路', 'residential', 3, 'branch', 320.0, 104.0831, 30.6675, 104.0831, 30.6705,
             ST_GeomFromText('LINESTRING(104.0831 30.6675, 104.0831 30.6705)'));

        INSERT INTO water(water_id, name, fclass, min_lon, min_lat, max_lon, max_lat, geom)
        VALUES
            (1, '景观水渠', 'water', 104.0815, 30.6702, 104.0840, 30.6705,
             ST_MakeEnvelope(104.0815, 30.6702, 104.0840, 30.6705));

        INSERT INTO plot_massing_schemes(
            plot_id, landuse_code, landuse_label, renewal_mode, height_m, height_limit_m,
            podium_height_m, tower_coverage_ratio, target_far, target_bcr, target_green_ratio,
            setback_m, floor_height_m, notes, updated_at
        ) VALUES (
            201, 'R2', '二类居住用地', '改（有机更新）', 24.0, 36.0,
            6.0, 0.45, 2.2, 0.35, 0.35,
            6.0, 3.3, '测试地块方案', 1766275200.0
        );
    """)
    db.execute("CHECKPOINT")
    return engine, folder


def _rect_wgs84(lon0: float, lat0: float, dlon: float, dlat: float) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[
            [lon0, lat0],
            [lon0 + dlon, lat0],
            [lon0 + dlon, lat0 + dlat],
            [lon0, lat0 + dlat],
            [lon0, lat0],
        ]],
    }


def _make_articulated_scene(*, lon_center: float = 116.40, lat_center: float = 39.90, include_proposed: bool = True) -> dict:
    site = _rect_wgs84(lon_center - 0.0020, lat_center - 0.0020, 0.0040, 0.0040)
    parcel = {
        "parcel_id": "P-01",
        "landuse_code": "R2",
        "setback_m": 5.0,
        "target_far": 2.4,
        "target_bcr": 0.35,
        "geometry": _rect_wgs84(lon_center - 0.0012, lat_center - 0.0012, 0.0024, 0.0024),
    }
    buildings = [
        {
            "building_id": "EX-1",
            "role": "existing",
            "podium_floors": 5,
            "tower_floors": 0,
            "floor_height_m": 3.2,
            "roof_type": "flat",
            "material_id": "existing_mass",
            "geometry": _rect_wgs84(lon_center - 0.0008, lat_center + 0.0003, 0.0005, 0.0003),
        },
    ]
    if include_proposed:
        buildings.append({
            "building_id": "PR-1",
            "role": "proposed",
            "podium_floors": 2,
            "tower_floors": 8,
            "podium_height_m": 9.0,
            "tower_height_m": 26.4,
            "tower_footprint_ratio": 0.55,
            "stepback_m": 3.0,
            "floor_height_m": 3.3,
            "roof_type": "gable",
            "material_id": "proposed_tower",
            "geometry": _rect_wgs84(lon_center - 0.0003, lat_center - 0.0006, 0.0007, 0.00045),
        })
    roads = [
        {
            "road_id": "RD-1",
            "road_class": "secondary",
            "width_m": 16.0,
            "geometry": {
                "type": "LineString",
                "coordinates": [[lon_center - 0.0018, lat_center], [lon_center + 0.0018, lat_center]],
            },
        }
    ]
    green_water = [
        {
            "id": "GW-1",
            "kind": "park",
            "geometry": _rect_wgs84(lon_center + 0.0007, lat_center + 0.0003, 0.0005, 0.0005),
        }
    ]
    return build_scene_ir_from_geometries(
        project_id="qa_geom",
        site_boundary_wgs84=site,
        parcels=[parcel],
        buildings=buildings,
        roads=roads,
        green_water=green_water,
        title="Articulated Test Scene",
        variant="A",
    )


def _metric_val(metrics: dict, *keys: str) -> float:
    for k in keys:
        if k in metrics and metrics[k] is not None:
            return float(metrics[k])
    raise AssertionError(f"None of keys {keys} found in metrics={metrics}")


# ── 1. Project -> CityJSON 2.0 Scene IR + Persistence + workspace.duckdb Immutability ──

def test_build_scene_ir_persistence_and_workspace_immutability(tmp_path):
    engine, folder = _seed_modeling_project(tmp_path)
    ws_path = folder / "workspace.duckdb"
    engine._connections.pop(PID).close()
    ws_sha_before = sha256(ws_path.read_bytes()).hexdigest()
    engine._get_connection(PID)

    try:
        ir = build_scene_ir_from_project(engine, folder, PID, variant="A", include_existing_buildings=True)
        assert ir["type"] == "CityJSON"
        assert ir["version"] == "2.0"
        assert ir["project_id"] == PID
        assert ir["scene_revision"] >= 1
        assert ir.get("schema_version", SCENE_IR_SCHEMA_VERSION) == SCENE_IR_SCHEMA_VERSION

        meta = ir["metadata"]
        crs_raw = str(meta["crs_epsg"])
        crs_epsg = int(crs_raw.split(":")[-1])
        assert 4513 <= crs_epsg <= 4554, f"Unexpected CGCS2000 EPSG: {crs_raw}"
        origin = meta["local_origin_m"]
        assert len(origin) == 3 and abs(float(origin[2])) < 1e-6
        assert ir["transform"]["translate"] == pytest.approx(origin, abs=1e-6)
        assert ir["transform"]["scale"] == [1, 1, 1]

        assert len(ir["site_boundary"]) >= 1
        assert len(ir["parcels"]) >= 2
        assert len(ir["buildings"]) >= 3
        assert len(ir["roads"]) >= 2
        assert len(ir["green_water"]) >= 1
        assert len(ir["cameras"]) >= 1
        assert isinstance(ir["CityObjects"], dict) and len(ir["CityObjects"]) > 0

        # Roundtrip dataclass conversion
        obj = UrbanDesignSceneIR.from_dict(ir)
        assert obj.to_dict()["scene_id"] == ir["scene_id"]

        # Persistence strictly in harness-proposals.duckdb
        store = SceneIRStore(folder, PID)
        store.save_scene(ir)
        loaded = store.get_scene(ir["scene_id"])
        assert loaded is not None
        assert loaded["scene_id"] == ir["scene_id"]
        assert loaded["scene_revision"] == ir["scene_revision"]
        listed = store.list_scenes(limit=10)
        assert any(row["scene_id"] == ir["scene_id"] for row in listed)

        store.record_export(
            scene_id=ir["scene_id"],
            target_dcc="cad",
            fmt="cad_dxf_zip",
            filename="ud_cad_test.zip",
            byte_size=1234,
            content_sha256="a" * 64,
            receipt={"ok": True},
        )
        exports = store.list_exports(scene_id=ir["scene_id"])
        assert len(exports) == 1
        assert exports[0]["target_dcc"] == "cad"

        # Proposals DB exists separately from workspace.duckdb
        assert (folder / "harness-proposals.duckdb").exists()

        # WGS84 overlay GeoJSON
        ov = scene_ir_to_wgs84_overlay(ir)
        assert ov["type"] == "FeatureCollection"
        assert len(ov["features"]) > 0
        layers = {f.get("properties", {}).get("layer") for f in ov["features"]}
        assert "boundary" in layers or "building_footprint" in layers
    finally:
        conn = engine._connections.pop(PID, None)
        if conn is not None:
            conn.close()

    assert sha256(ws_path.read_bytes()).hexdigest() == ws_sha_before


# ── 2. Semantic Editing & Metric Recomputation ──

def test_apply_semantic_edit_recomputes_metrics_and_bumps_revision():
    ir = _make_articulated_scene()
    rev0 = ir["scene_revision"]
    gfa0 = _metric_val(ir["metrics"], "total_gfa_m2", "gfa_m2", "total_gfa")
    far0 = _metric_val(ir["metrics"], "far", "estimated_far")

    edited = apply_semantic_edit(
        ir,
        [
            {
                "op": "set_podium_tower",
                "building_id": "PR-1",
                "podium_floors": 3,
                "tower_floors": 16,
                "tower_footprint_ratio": 0.65,
                "stepback_m": 4.0,
            },
            {
                "op": "set_roof_type",
                "building_id": "PR-1",
                "roof_type": "hip",
            },
            {
                "op": "set_material",
                "building_id": "PR-1",
                "material_id": "proposed_brick",
            },
            {
                "op": "set_parcel_setback",
                "parcel_id": "P-01",
                "setback_m": 8.0,
            },
            {
                "op": "add_camera",
                "name": "Plaza_Corner",
                "position_local_m": [10.0, 10.0, 1.7],
                "target_local_m": [120.0, 120.0, 18.0],
            },
        ],
    )
    assert edited["scene_revision"] > rev0
    pr = next(b for b in edited["buildings"] if b["building_id"] == "PR-1")
    assert pr["podium_floors"] == 3
    assert pr["tower_floors"] == 16
    assert pr["roof_type"] == "hip" and pr["roof_type"] in ALLOWED_ROOF_TYPES
    assert pr["material_id"] == "proposed_brick"

    parcel = next(p for p in edited["parcels"] if p["parcel_id"] == "P-01")
    assert parcel["setback_m"] == pytest.approx(8.0)
    assert any(c.get("name") == "Plaza_Corner" for c in edited["cameras"])

    recomputed = recompute_scene_metrics(edited)
    recomputed_metrics = recomputed["metrics"] if "metrics" in recomputed else recomputed
    gfa1 = _metric_val(recomputed_metrics, "total_gfa_m2", "gfa_m2", "total_gfa")
    far1 = _metric_val(recomputed_metrics, "far", "estimated_far")
    bcr1 = _metric_val(recomputed_metrics, "bcr_pct", "bcr", "estimated_bcr")
    assert gfa1 > gfa0
    assert far1 > far0
    assert 0.0 < bcr1 <= 100.0

    # set_building_floors updates floors & reduces GFA
    shrunk = apply_semantic_edit(edited, [{"op": "set_building_floors", "building_id": "PR-1", "floors": 4}])
    gfa2 = _metric_val(shrunk["metrics"], "total_gfa_m2", "gfa_m2", "total_gfa")
    assert gfa2 < gfa1

    # remove_proposed_building
    removed = apply_semantic_edit(shrunk, [{"op": "remove_proposed_building", "building_id": "PR-1"}])
    assert all(b["building_id"] != "PR-1" for b in removed["buildings"])
    assert any(b["building_id"] == "EX-1" for b in removed["buildings"])

    # Invalid op fails cleanly with SceneIRError
    with pytest.raises(SceneIRError):
        apply_semantic_edit(ir, [{"op": "raw_vertex_hack", "building_id": "PR-1"}])
    with pytest.raises(SceneIRError):
        apply_semantic_edit(ir, [{"op": "set_roof_type", "building_id": "MISSING", "roof_type": "flat"}])


# ── 3. Real `trimesh` GLB / OBJ+MTL / Collada DAE / PNG Roundtrip ──

def test_trimesh_real_roundtrip_glb_obj_dae_and_preview():
    ir = _make_articulated_scene()
    scene, stats = build_trimesh_scene(ir)
    assert isinstance(scene, trimesh.Scene)
    assert len(scene.geometry) > 0
    assert stats.get("triangle_count", stats.get("triangles", 0)) > 0 or len(scene.geometry) >= 2

    # Binary glTF 2.0 roundtrip via trimesh.load
    glb = compile_glb_bytes(ir, validate_roundtrip=True)
    assert glb[:4] == b"glTF"
    loaded = trimesh.load(io.BytesIO(glb), file_type="glb")
    if isinstance(loaded, trimesh.Scene):
        assert len(loaded.geometry) > 0
        total_faces = sum(len(g.faces) for g in loaded.geometry.values() if hasattr(g, "faces"))
    else:
        total_faces = len(loaded.faces)
    assert total_faces > 0

    # OBJ + MTL grouped output
    obj_text, mtl_text = compile_obj_mtl(ir)
    assert "\ng " in obj_text or obj_text.startswith("g ")
    assert "mtllib " in obj_text
    assert "usemtl " in obj_text
    assert "\nv " in obj_text and "\nf " in obj_text
    assert "newmtl " in mtl_text and "Kd " in mtl_text

    # Collada 1.4.1 XML roundtrip
    dae_xml = compile_collada_dae(ir)
    root = ET.fromstring(dae_xml)
    nodes = [el for el in root.iter() if el.tag.endswith("node")]
    materials = [el for el in root.iter() if el.tag.endswith("material")]
    assert len(nodes) > 0
    assert len(materials) > 0

    # PIL isometric white-model fallback PNG
    png_bytes = render_scene_preview_png(ir, width=320, height=240, camera_name="Birdseye_SW")
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    img = Image.open(io.BytesIO(png_bytes))
    assert img.size == (320, 240)


# ── 4. True 3D Ray-Tracing Physics (Latitude, Blocker, SVF, View Corridor, Empty) ──

def _scene_two_blocks(*, lon: float, lat: float, south_floors: int):
    # Target north building centered near lat + 0.0002; south building 25m-35m south
    return build_scene_ir_from_geometries(
        project_id="qa_ray",
        site_boundary_wgs84=_rect_wgs84(lon - 0.0020, lat - 0.0020, 0.0040, 0.0040),
        parcels=[{"parcel_id": "P1", "geometry": _rect_wgs84(lon - 0.0010, lat - 0.0010, 0.0020, 0.0020)}],
        buildings=[
            {
                "building_id": "NORTH",
                "role": "proposed",
                "podium_floors": 3,
                "tower_floors": 0,
                "floor_height_m": 3.0,
                "geometry": _rect_wgs84(lon - 0.00018, lat + 0.00015, 0.00036, 0.00018),
            },
            {
                "building_id": "SOUTH",
                "role": "proposed",
                "podium_floors": south_floors,
                "tower_floors": 0,
                "floor_height_m": 3.2,
                "geometry": _rect_wgs84(lon - 0.00040, lat - 0.00022, 0.00080, 0.00020),
            },
        ],
    )


def _extract_target_hours(ray_res: dict, bldg_id: str) -> float:
    sun = ray_res["sunlight_3d"]
    for key in ("by_building", "buildings", "results"):
        entries = sun.get(key)
        if isinstance(entries, list):
            for item in entries:
                if str(item.get("building_id")) == bldg_id:
                    for hk in ("sunshine_hours", "avg_sunshine_hours", "avg_hours", "min_hours", "hours"):
                        if hk in item and item[hk] is not None:
                            return float(item[hk])
    for hk in ("min_sunlight_hours", "avg_sunlight_hours", "min_hours", "avg_hours"):
        if hk in sun and sun[hk] is not None:
            return float(sun[hk])
    raise AssertionError(f"Could not extract sunlight hours from {sun}")


def test_raytrace_3d_physics_latitude_blocker_svf_corridor_and_empty():
    # Beijing (39.9N) vs Guangzhou (23.1N) on dahan day
    bj_ir = _scene_two_blocks(lon=116.40, lat=39.90, south_floors=18)
    gz_ir = _scene_two_blocks(lon=113.30, lat=23.10, south_floors=18)
    bj = raytrace_scene_3d(bj_ir, standard_day="dahan", step_minutes=15, svf_grid_step_m=30.0)
    gz = raytrace_scene_3d(gz_ir, standard_day="dahan", step_minutes=15, svf_grid_step_m=30.0)
    assert bj["status"] in {"ok", "blocked"} and gz["status"] in {"ok", "blocked"}
    assert gz["noon_solar_altitude_deg"] > bj["noon_solar_altitude_deg"] + 12.0
    # At lower solar altitude (Beijing), tall south blocker casts longer shadow on NORTH
    bj_north = _extract_target_hours(bj, "NORTH")
    gz_north = _extract_target_hours(gz, "NORTH")
    assert gz_north >= bj_north
    assert (gz_north - bj_north) > 0.0 or bj["noon_solar_altitude_deg"] < gz["noon_solar_altitude_deg"]

    # Tall south blocker reduces north building 3D sunlight hours vs low south building
    low_ir = _scene_two_blocks(lon=116.40, lat=39.90, south_floors=1)
    low = raytrace_scene_3d(low_ir, standard_day="dahan", step_minutes=15, svf_grid_step_m=30.0)
    low_north = _extract_target_hours(low, "NORTH")
    assert bj_north < low_north, f"Expected tall blocker ({bj_north}h) < low ({low_north}h)"

    # SVF in (0, 1]
    svf = bj["svf_3d"]
    svf_val = float(svf.get("mean_svf", svf.get("avg_svf", svf.get("svf", -1.0))))
    assert 0.0 < svf_val <= 1.0

    # 3D view-corridor detects tall occluder between south observer and north target
    ext = bj_ir["metadata"]["local_extent_m"]
    mid_x = (float(ext[0]) + float(ext[3])) * 0.5
    obs_local = [mid_x, float(ext[1]) + 5.0, 2.0]
    tgt_local = [mid_x, float(ext[4]) - 5.0, 10.0]
    corridor_res = raytrace_scene_3d(
        bj_ir,
        standard_day="dahan",
        step_minutes=30,
        svf_grid_step_m=40.0,
        view_corridor={"observer_local_m": obs_local, "target_local_m": tgt_local},
    )
    vc = corridor_res.get("view_corridor_3d") or {}
    assert vc.get("status") in {"blocked", "obstructed", "occluded", "ok", "clear"}
    assert vc.get("obstructed") is True and "SOUTH" in (vc.get("occluder_building_ids") or [])

    # Empty buildings -> insufficient_data
    empty_ir = build_scene_ir_from_geometries(
        project_id="qa_empty",
        site_boundary_wgs84=_rect_wgs84(116.40, 39.90, 0.002, 0.002),
        buildings=[],
    )
    empty_res = raytrace_scene_3d(empty_ir)
    assert empty_res["status"] == "insufficient_data"


# ── 5. Real `ezdxf` Bidirectional CAD Roundtrip, Audit & DWG Guard ──

def test_ezdxf_bidirectional_roundtrip_and_audit():
    ir = _make_articulated_scene()

    # 2D DXF roundtrip
    dxf_2d_bytes, receipt_2d = export_cad_2d_dxf(ir, include_titleblock=True, include_hatch=True, include_dims=True)
    assert receipt_2d.get("roundtrip_passed", True) is True
    doc2d = ezdxf.read(io.StringIO(dxf_2d_bytes.decode("utf-8")))
    assert doc2d.header.get("$INSUNITS") == 6
    layer_names = {layer.dxf.name for layer in doc2d.layers}
    expected_layers = set(CAD_2D_LAYERS.keys()) if isinstance(CAD_2D_LAYERS, dict) else set(CAD_2D_LAYERS)
    assert len(expected_layers) == 10
    assert expected_layers <= layer_names
    msp2d = doc2d.modelspace()
    assert len(list(msp2d.query("HATCH"))) > 0
    assert len(list(msp2d.query("DIMENSION"))) > 0

    # 3D DXF roundtrip
    dxf_3d_bytes, receipt_3d = export_cad_3d_dxf(ir)
    assert receipt_3d.get("roundtrip_passed", True) is True
    doc3d = ezdxf.read(io.StringIO(dxf_3d_bytes.decode("utf-8")))
    assert len(list(doc3d.modelspace().query("3DFACE"))) > 0

    # Full CAD ZIP bundle
    zip_bytes, zip_receipt = build_cad_zip_bundle(ir, mode="both")
    assert zip_receipt.get("roundtrip_passed", True) is True
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        for req in ("plan_2d.dxf", "massing_3d.dxf", "projection.prj", "origin_meta.json", "gb45438_metadata.json", "cad_audit_receipt.json"):
            assert req in names, f"Missing {req} in CAD bundle: {names}"
        gb_meta = json.loads(zf.read("gb45438_metadata.json").decode("utf-8"))
        assert "standard" in gb_meta or "gb" in json.dumps(gb_meta).lower()
        assert len(zf.read("projection.prj").decode("utf-8").strip()) > 20
        reopened_2d = ezdxf.read(io.StringIO(zf.read("plan_2d.dxf").decode("utf-8")))
        reopened_3d = ezdxf.read(io.StringIO(zf.read("massing_3d.dxf").decode("utf-8")))
        assert len(list(reopened_3d.modelspace().query("3DFACE"))) > 0
        assert len(list(reopened_2d.modelspace().query("HATCH"))) > 0

    # Import & audit: meter-scale DXF with 1 closed + 1 open polyline
    d_m = ezdxf.new("R2010")
    d_m.header["$INSUNITS"] = 6
    m = d_m.modelspace()
    m.add_lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], close=True)
    m.add_lwpolyline([(120, 0), (180, 0), (180, 50)], close=False)
    buf_m = io.StringIO()
    d_m.write(buf_m)
    audit_m = import_and_audit_dxf(buf_m.getvalue().encode("utf-8"), filename="site_m.dxf")
    assert audit_m["status"] in {"ok", "warning"}
    pa = audit_m["polyline_audit"]
    assert pa["closed_count"] >= 1
    assert pa["open_count"] >= 1

    # Import & audit: millimeter-magnitude DXF flagged
    d_mm = ezdxf.new("R2010")
    d_mm.header["$INSUNITS"] = 4
    mm_msp = d_mm.modelspace()
    mm_msp.add_lwpolyline([(0, 0), (150000, 0), (150000, 120000), (0, 120000)], close=True)
    buf_mm = io.StringIO()
    d_mm.write(buf_mm)
    audit_mm = import_and_audit_dxf(buf_mm.getvalue().encode("utf-8"), filename="site_mm.dxf")
    diag_blob = json.dumps(audit_mm.get("coordinate_diagnosis", {}), ensure_ascii=False).lower()
    warn_blob = json.dumps(audit_mm.get("warnings", []), ensure_ascii=False).lower()
    assert "mm" in diag_blob or "millimeter" in diag_blob or "毫米" in diag_blob or "mm" in warn_blob or "毫米" in warn_blob

    # Binary AC1032 DWG rejection
    dwg_bytes = b"AC1032\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00" + b"\x01" * 64
    dwg_res = import_and_audit_dxf(dwg_bytes, filename="legacy.dwg")
    assert dwg_res["status"] == "blocked"
    assert dwg_res["reason_code"] == "UNSUPPORTED_BINARY_DWG"
