"""Trimesh 3D articulated mesh compiler (GLB / OBJ+MTL / Collada 1.4.1 DAE) & true 3D ray-tracing physics.

Strict Invariants:
- Lazy-imports `trimesh` inside functions so backend startup pays zero import overhead.
- Builds watertight 3D solids for podiums, recessed towers, gable/hip/terrace roofs, roads, and landscape pads
  in local CGCS2000 meters.
- True 3D ray-triangle intersection (vectorized Möller-Trumbore with 3D AABB culling over `trimesh.Trimesh`
  triangle arrays) powers GB 50180 3D south-facade sunlight hours, upper-hemisphere 3D Sky View Factor (SVF),
  and 3D view-corridor visibility/intrusion detection.
- Missing buildings strictly return `status="insufficient_data"` (never fake 0 or `ok`).
"""
from __future__ import annotations

from io import BytesIO
import math
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import numpy as np
from pyproj import Transformer
from shapely import affinity, constrained_delaunay_triangles
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, mapping
from shapely.geometry.polygon import orient
from shapely.ops import transform as shapely_transform, unary_union

from desktop.backend.harness_core.rust_spatial_kernel import (
    is_rust_spatial_kernel_available,
    rust_raycast_triangles_any,
    rust_raycast_triangles_first_hit,
)
from desktop.backend.harness_modeling.scene_ir import (
    MATERIAL_PALETTE,
    UrbanDesignSceneIR,
    _ring_to_polygon,
    normalize_scene_ir,
)
from desktop.backend.harness_planning.sunlight_fire import (
    MIN_SOLAR_ALTITUDE_DEG,
    STANDARD_DAYS,
    _classify_offsite_point_pairs,
    _resolve_hemisphere,
    solar_position,
)

RAYTRACE_3D_REV = "l6a-raytrace-3d.v2"


def _load_trimesh():
    try:
        import trimesh
    except ImportError as exc:
        raise RuntimeError("TRIMESH_UNAVAILABLE") from exc
    return trimesh


def _material_spec(material_id: str | None) -> dict[str, Any]:
    key = str(material_id or "proposed_concrete")
    return MATERIAL_PALETTE.get(key, MATERIAL_PALETTE["proposed_concrete"])


def _material_rgba_u8(material_id: str | None) -> list[int]:
    spec = _material_spec(material_id)
    rgb = spec.get("rgb255") or [210, 205, 195]
    alpha = int(round(max(0.0, min(1.0, float(spec.get("opacity", 1.0)))) * 255))
    return [int(rgb[0]), int(rgb[1]), int(rgb[2]), alpha]


def _apply_mesh_material(mesh: Any, material_id: str) -> None:
    trimesh = _load_trimesh()
    rgba = _material_rgba_u8(material_id)
    spec = _material_spec(material_id)
    try:
        mat = trimesh.visual.material.PBRMaterial(
            name=material_id,
            baseColorFactor=rgba,
            metallicFactor=float(spec.get("metallic", 0.05)),
            roughnessFactor=float(spec.get("roughness", 0.75)),
            alphaMode="BLEND" if rgba[3] < 255 else "OPAQUE",
        )
        mesh.visual = trimesh.visual.TextureVisuals(material=mat)
    except Exception:
        mesh.visual.face_colors = rgba


def _extrude_polygon_solid(poly: Polygon, z0: float, z1: float, material_id: str) -> Any | None:
    """Create a guaranteed watertight 3D prism Trimesh from any valid 2D Shapely Polygon."""
    if poly is None or poly.is_empty or z1 <= z0 + 1e-4:
        return None
    if not poly.is_valid:
        poly = poly.buffer(0)
        if poly.is_empty:
            return None
        if isinstance(poly, MultiPolygon):
            poly = max(poly.geoms, key=lambda p: p.area)
    poly = orient(poly, sign=1.0)
    if poly.area < 1e-3:
        return None

    trimesh = _load_trimesh()
    tri_col = constrained_delaunay_triangles(poly)
    tris = [g for g in getattr(tri_col, "geoms", []) if isinstance(g, Polygon) and g.area > 1e-7]
    if not tris:
        return None

    pt_index: dict[tuple[float, float], int] = {}
    pts_2d: list[tuple[float, float]] = []

    def _idx(x: float, y: float) -> int:
        key = (round(float(x), 5), round(float(y), 5))
        if key not in pt_index:
            pt_index[key] = len(pts_2d)
            pts_2d.append((float(x), float(y)))
        return pt_index[key]

    # Register ring vertices first so wall edges share exact vertex indices with CDT caps
    ext_ring = [_idx(c[0], c[1]) for c in list(poly.exterior.coords)[:-1]]
    hole_rings = [[_idx(c[0], c[1]) for c in list(h.coords)[:-1]] for h in poly.interiors]

    tri_indices: list[tuple[int, int, int]] = []
    for t in tris:
        tc = list(t.exterior.coords)[:3]
        if len(tc) < 3:
            continue
        ia, ib, ic = _idx(tc[0][0], tc[0][1]), _idx(tc[1][0], tc[1][1]), _idx(tc[2][0], tc[2][1])
        if ia == ib or ib == ic or ia == ic:
            continue
        ax, ay = pts_2d[ia]
        bx, by = pts_2d[ib]
        cx, cy = pts_2d[ic]
        cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        if abs(cross) < 1e-9:
            continue
        if cross < 0:
            ib, ic = ic, ib
        tri_indices.append((ia, ib, ic))

    if not tri_indices:
        return None

    n = len(pts_2d)
    verts = np.zeros((2 * n, 3), dtype=np.float64)
    for i, (x, y) in enumerate(pts_2d):
        verts[i] = (x, y, z0)
        verts[n + i] = (x, y, z1)

    faces: list[list[int]] = []
    # Top cap (+Z) & bottom cap (-Z)
    for ia, ib, ic in tri_indices:
        faces.append([n + ia, n + ib, n + ic])
        faces.append([ia, ic, ib])

    # Side walls (exterior CCW and holes CW both yield outward-pointing normals with this winding)
    for ring in [ext_ring] + hole_rings:
        m = len(ring)
        if m < 3:
            continue
        for i in range(m):
            ia = ring[i]
            ib = ring[(i + 1) % m]
            if ia == ib:
                continue
            faces.append([ia, ib, n + ib])
            faces.append([ia, n + ib, n + ia])

    mesh = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=True)
    if mesh.volume < 0:
        mesh.invert()
    _apply_mesh_material(mesh, material_id)
    return mesh


def _obb_corners_long_first(poly: Polygon) -> list[tuple[float, float]] | None:
    """Return 4 CCW corners `(p0, p1, p2, p3)` of the minimum rotated rectangle where `(p0, p1)` is the longer edge."""
    try:
        mrr = orient(poly.minimum_rotated_rectangle, sign=1.0)
        coords = [(float(c[0]), float(c[1])) for c in list(mrr.exterior.coords)[:-1]]
        if len(coords) != 4:
            return None
        e01 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
        e12 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
        if e12 > e01:
            coords = [coords[1], coords[2], coords[3], coords[0]]
        return coords
    except Exception:
        return None


def _build_roof_solid(
    top_poly: Polygon,
    z_base: float,
    roof_type: str,
    roof_height_m: float,
) -> Any | None:
    """Build watertight articulated 3D roof solid (`gable`, `hip`, `terrace`)."""
    if roof_type == "flat" or roof_height_m <= 0.1 or top_poly is None or top_poly.is_empty:
        return None

    trimesh = _load_trimesh()
    if roof_type == "terrace":
        recessed = affinity.scale(top_poly, xfact=0.68, yfact=0.68, origin="centroid").intersection(top_poly)
        if isinstance(recessed, MultiPolygon):
            recessed = max(recessed.geoms, key=lambda p: p.area)
        if isinstance(recessed, Polygon) and recessed.area >= 4.0:
            return _extrude_polygon_solid(recessed, z_base, z_base + roof_height_m, "roof_slate")
        return None

    corners = _obb_corners_long_first(top_poly)
    if corners is None:
        return None
    p0, p1, p2, p3 = corners
    # Long edges: (p0 -> p1) and (p3 -> p2); Short edges: (p1 -> p2) and (p3 -> p0)
    mid_start = ((p0[0] + p3[0]) * 0.5, (p0[1] + p3[1]) * 0.5)
    mid_end = ((p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5)
    long_len = math.hypot(mid_end[0] - mid_start[0], mid_end[1] - mid_start[1])
    short_len = math.hypot(p3[0] - p0[0], p3[1] - p0[1])
    if long_len < 0.5 or short_len < 0.5:
        return None

    if roof_type == "hip":
        inset_frac = min(0.42, (0.45 * short_len) / long_len)
        r0 = (
            mid_start[0] + inset_frac * (mid_end[0] - mid_start[0]),
            mid_start[1] + inset_frac * (mid_end[1] - mid_start[1]),
        )
        r1 = (
            mid_end[0] - inset_frac * (mid_end[0] - mid_start[0]),
            mid_end[1] - inset_frac * (mid_end[1] - mid_start[1]),
        )
    else:  # gable
        r0, r1 = mid_start, mid_end

    z_top = z_base + roof_height_m
    verts = np.array(
        [
            [p0[0], p0[1], z_base],  # 0
            [p1[0], p1[1], z_base],  # 1
            [p2[0], p2[1], z_base],  # 2
            [p3[0], p3[1], z_base],  # 3
            [r0[0], r0[1], z_top],   # 4
            [r1[0], r1[1], z_top],   # 5
        ],
        dtype=np.float64,
    )
    faces = np.array(
        [
            # Bottom cap (-Z)
            [0, 2, 1],
            [0, 3, 2],
            # South/Front slope (0, 1, 5, 4)
            [0, 1, 5],
            [0, 5, 4],
            # North/Back slope (2, 3, 4, 5)
            [2, 3, 4],
            [2, 4, 5],
            # End cap 1 (1, 2, 5)
            [1, 2, 5],
            # End cap 0 (3, 0, 4)
            [3, 0, 4],
        ],
        dtype=np.int64,
    )
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    if mesh.volume < 0:
        mesh.invert()
    _apply_mesh_material(mesh, "roof_slate")
    return mesh


def _compile_scene_parts(scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compile all semantic 3D mesh parts (`name`, `group`, `material_id`, `building_id`, `role`, `mesh`)."""
    doc = normalize_scene_ir(scene_ir)
    parts: list[dict[str, Any]] = []

    # 1. Ground slab (subtle base from z=-0.4 to z=0.0)
    sb = doc.get("site_boundary")
    ground_poly: Polygon | None = None
    if isinstance(sb, dict) and sb.get("rings_local_m"):
        ground_poly = _ring_to_polygon(sb["rings_local_m"][0], sb["rings_local_m"][1:])
    if ground_poly is None:
        ext = (doc.get("metadata") or {}).get("local_extent_m") or [0.0, 0.0, 0.0, 100.0, 100.0, 0.0]
        pad = 15.0
        ground_poly = Polygon([
            (ext[0] - pad, ext[1] - pad),
            (ext[3] + pad, ext[1] - pad),
            (ext[3] + pad, ext[4] + pad),
            (ext[0] - pad, ext[4] + pad),
        ])
    g_mesh = _extrude_polygon_solid(ground_poly, -0.4, 0.0, "ground_slab")
    if g_mesh is not None:
        parts.append({
            "name": "UD_01_Ground",
            "group": "UD_01_Boundary",
            "material_id": "ground_slab",
            "building_id": None,
            "role": "ground",
            "mesh": g_mesh,
        })

    # 2. Road corridors (thin pavement pad z=0.0..0.12)
    for idx, rd in enumerate(doc.get("roads") or []):
        poly = _ring_to_polygon(rd.get("polygon_local_m") or [])
        if poly is None and rd.get("centerline_local_m") and len(rd["centerline_local_m"]) >= 2:
            ln = LineString(rd["centerline_local_m"])
            buf = ln.buffer(float(rd.get("width_m") or 8.0) * 0.5, cap_style=2, join_style=2)
            if isinstance(buf, Polygon):
                poly = buf
        if poly is not None:
            r_mesh = _extrude_polygon_solid(poly, 0.0, 0.12, "road_asphalt")
            if r_mesh is not None:
                rid = str(rd.get("road_id") or f"r_{idx + 1}")
                parts.append({
                    "name": f"UD_06_Road_{rid}",
                    "group": "UD_06_Roads",
                    "material_id": "road_asphalt",
                    "building_id": None,
                    "role": "road",
                    "mesh": r_mesh,
                })

    # 3. Green & Water pads (z=0.0..0.18)
    for idx, gw in enumerate(doc.get("green_water") or []):
        poly = _ring_to_polygon(gw.get("footprint_local_m") or [])
        if poly is None:
            continue
        kind = str(gw.get("kind") or "park").lower()
        mat_id = "water_blue" if kind == "water" else ("plaza_stone" if kind == "plaza" else "green_park")
        z_top = 0.08 if kind == "water" else 0.18
        gw_mesh = _extrude_polygon_solid(poly, 0.0, z_top, mat_id)
        if gw_mesh is not None:
            gid = str(gw.get("feature_id") or f"gw_{idx + 1}")
            parts.append({
                "name": f"UD_07_GreenWater_{gid}",
                "group": "UD_07_GreenWater",
                "material_id": mat_id,
                "building_id": None,
                "role": "landscape",
                "mesh": gw_mesh,
            })

    # 4. Buildings (existing + proposed podium/tower/roof)
    watertight_bldg_parts = 0
    bldg_mesh_count = 0
    for b in doc.get("buildings") or []:
        bid = str(b.get("building_id") or "bldg")
        role = str(b.get("role") or "proposed")
        poly = _ring_to_polygon(b.get("footprint_local_m") or [], b.get("holes_local_m"))
        if poly is None:
            continue

        podium_h = float(b.get("podium_height_m") or 0.0)
        tower_h = float(b.get("tower_height_m") or 0.0)
        roof_type = str(b.get("roof_type") or "flat")
        roof_h = float(b.get("roof_height_m") or 0.0)
        mat_id = str(b.get("material_id") or ("existing_gray" if role == "existing" else "proposed_concrete"))
        tower_mat = str(b.get("tower_material_id") or ("proposed_glass" if role == "proposed" else mat_id))

        if podium_h <= 0.0 and tower_h <= 0.0:
            podium_h = max(3.0, float(b.get("total_height_m") or 9.0))

        z_cursor = 0.0
        top_poly = poly

        if podium_h > 0.0:
            p_mesh = _extrude_polygon_solid(poly, 0.0, podium_h, mat_id)
            if p_mesh is not None:
                prefix = "UD_03_Existing" if role == "existing" else "UD_04_Proposed_Podium"
                grp = "UD_03_Existing" if role == "existing" else "UD_04_Proposed_Podium"
                parts.append({
                    "name": f"{prefix}_{bid}",
                    "group": grp,
                    "material_id": mat_id,
                    "building_id": bid,
                    "role": role,
                    "part_kind": "podium",
                    "mesh": p_mesh,
                })
                bldg_mesh_count += 1
                if p_mesh.is_watertight:
                    watertight_bldg_parts += 1
                z_cursor = podium_h

        if tower_h > 0.0:
            t_poly = _ring_to_polygon(b.get("tower_footprint_local_m") or []) or poly
            t_mesh = _extrude_polygon_solid(t_poly, z_cursor, z_cursor + tower_h, tower_mat)
            if t_mesh is not None:
                prefix = "UD_03_Existing_Upper" if role == "existing" else "UD_05_Proposed_Tower"
                grp = "UD_03_Existing" if role == "existing" else "UD_05_Proposed_Tower"
                parts.append({
                    "name": f"{prefix}_{bid}",
                    "group": grp,
                    "material_id": tower_mat,
                    "building_id": bid,
                    "role": role,
                    "part_kind": "tower",
                    "mesh": t_mesh,
                })
                bldg_mesh_count += 1
                if t_mesh.is_watertight:
                    watertight_bldg_parts += 1
                z_cursor += tower_h
                top_poly = t_poly

        if roof_type != "flat" and roof_h > 0.1:
            r_mesh = _build_roof_solid(top_poly, z_cursor, roof_type, roof_h)
            if r_mesh is not None:
                parts.append({
                    "name": f"UD_05_Roof_{bid}",
                    "group": "UD_05_Proposed_Roof" if role == "proposed" else "UD_03_Existing",
                    "material_id": "roof_slate",
                    "building_id": bid,
                    "role": role,
                    "part_kind": "roof",
                    "mesh": r_mesh,
                })
                bldg_mesh_count += 1
                if r_mesh.is_watertight:
                    watertight_bldg_parts += 1

    stats = {
        "node_count": len(parts),
        "mesh_count": len(parts),
        "vertex_count": int(sum(len(p["mesh"].vertices) for p in parts)),
        "face_count": int(sum(len(p["mesh"].faces) for p in parts)),
        "building_mesh_count": bldg_mesh_count,
        "watertight_building_parts": watertight_bldg_parts,
    }
    return parts, stats


def build_trimesh_scene(scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> tuple[Any, dict[str, Any]]:
    """Construct a `trimesh.Scene` with semantic named nodes and PBR materials."""
    trimesh = _load_trimesh()
    parts, stats = _compile_scene_parts(scene_ir)
    scene = trimesh.Scene()
    for p in parts:
        scene.add_geometry(p["mesh"], node_name=p["name"], geom_name=p["name"])
    return scene, stats


def compile_glb_bytes(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    validate_roundtrip: bool = True,
) -> bytes:
    """Compile Scene IR into binary glTF 2.0 (`.glb`), verified loadable via `trimesh.load`."""
    trimesh = _load_trimesh()
    scene, _ = build_trimesh_scene(scene_ir)
    glb_data = scene.export(file_type="glb")
    if isinstance(glb_data, str):
        glb_bytes = glb_data.encode("utf-8")
    else:
        glb_bytes = bytes(glb_data)
    if validate_roundtrip:
        loaded = trimesh.load(BytesIO(glb_bytes), file_type="glb")
        if isinstance(loaded, trimesh.Scene):
            if len(loaded.geometry) == 0:
                raise RuntimeError("GLB_ROUNDTRIP_EMPTY_SCENE")
        elif len(getattr(loaded, "faces", [])) == 0:
            raise RuntimeError("GLB_ROUNDTRIP_EMPTY_MESH")
    return glb_bytes


def compile_obj_mtl(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    mtl_filename: str = "scene_sketchup.mtl",
) -> tuple[str, str]:
    """Compile Scene IR into grouped Wavefront `.obj` and `.mtl` strings in local meters."""
    parts, _ = _compile_scene_parts(scene_ir)
    used_mats: list[str] = []
    seen_mats: set[str] = set()

    obj_lines: list[str] = [
        "# UltimateDESIGN Harness L5-B Wavefront OBJ (Local Metric CRS, Z-Up)",
        f"mtllib {mtl_filename}",
        "",
    ]
    v_offset = 1
    vn_offset = 1

    for p in parts:
        mesh = p["mesh"]
        mat_id = p["material_id"]
        if mat_id not in seen_mats:
            seen_mats.add(mat_id)
            used_mats.append(mat_id)
        safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in p["name"])
        obj_lines.append(f"o {safe_name}")
        obj_lines.append(f"g {safe_name}")
        obj_lines.append(f"usemtl {mat_id}")

        verts = mesh.vertices
        for v in verts:
            obj_lines.append(f"v {v[0]:.4f} {v[1]:.4f} {v[2]:.4f}")

        fnorms = mesh.face_normals
        for n in fnorms:
            obj_lines.append(f"vn {n[0]:.5f} {n[1]:.5f} {n[2]:.5f}")

        faces = mesh.faces
        for fi, f in enumerate(faces):
            i0 = int(f[0]) + v_offset
            i1 = int(f[1]) + v_offset
            i2 = int(f[2]) + v_offset
            ni = fi + vn_offset
            obj_lines.append(f"f {i0}//{ni} {i1}//{ni} {i2}//{ni}")
        obj_lines.append("")
        v_offset += len(verts)
        vn_offset += len(faces)

    mtl_lines: list[str] = ["# UltimateDESIGN Harness L5-B Material Library", ""]
    for mat_id in used_mats:
        spec = _material_spec(mat_id)
        rgba = spec.get("rgba") or [0.8, 0.8, 0.8, 1.0]
        opacity = float(spec.get("opacity", 1.0))
        mtl_lines.extend([
            f"newmtl {mat_id}",
            f"Ka {rgba[0]*0.25:.4f} {rgba[1]*0.25:.4f} {rgba[2]*0.25:.4f}",
            f"Kd {rgba[0]:.4f} {rgba[1]:.4f} {rgba[2]:.4f}",
            "Ks 0.1500 0.1500 0.1500",
            "Ns 32.0000",
            f"d {opacity:.4f}",
            "illum 2",
            "",
        ])

    return "\n".join(obj_lines), "\n".join(mtl_lines)


def compile_collada_dae(scene_ir: dict[str, Any] | UrbanDesignSceneIR) -> str:
    """Compile Scene IR into clean Collada 1.4.1 XML with semantic `<node>` groups & `<material>` library."""
    doc = normalize_scene_ir(scene_ir)
    parts, _ = _compile_scene_parts(scene_ir)
    used_mats: list[str] = []
    seen_mats: set[str] = set()
    for p in parts:
        m = p["material_id"]
        if m not in seen_mats:
            seen_mats.add(m)
            used_mats.append(m)

    lines: list[str] = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">',
        "  <asset>",
        "    <contributor>",
        "      <author>UltimateDESIGN-Harness-L5B</author>",
        "      <authoring_tool>UltimateDESIGN CityJSON 3D Compiler</authoring_tool>",
        "    </contributor>",
        f"    <created>{xml_escape(str(doc.get('created_at') or ''))}</created>",
        f"    <modified>{xml_escape(str(doc.get('updated_at') or ''))}</modified>",
        '    <unit name="meter" meter="1.0"/>',
        "    <up_axis>Z_UP</up_axis>",
        "  </asset>",
        "  <library_effects>",
    ]
    for mat_id in used_mats:
        spec = _material_spec(mat_id)
        rgba = spec.get("rgba") or [0.8, 0.8, 0.8, 1.0]
        eid = xml_escape(f"fx_{mat_id}")
        lines.extend([
            f'    <effect id="{eid}">',
            "      <profile_COMMON>",
            '        <technique sid="common">',
            "          <lambert>",
            f"            <diffuse><color>{rgba[0]:.4f} {rgba[1]:.4f} {rgba[2]:.4f} {rgba[3]:.4f}</color></diffuse>",
            "          </lambert>",
            "        </technique>",
            "      </profile_COMMON>",
            "    </effect>",
        ])
    lines.append("  </library_effects>")

    lines.append("  <library_materials>")
    for mat_id in used_mats:
        mid = xml_escape(f"mat_{mat_id}")
        eid = xml_escape(f"#fx_{mat_id}")
        lines.append(f'    <material id="{mid}" name="{xml_escape(mat_id)}"><instance_effect url="{eid}"/></material>')
    lines.append("  </library_materials>")

    lines.append("  <library_geometries>")
    node_entries: list[tuple[str, str, str, str]] = []
    for idx, p in enumerate(parts):
        mesh = p["mesh"]
        safe_id = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in p["name"])
        gid = f"geom_{idx}_{safe_id}"
        nid = f"node_{idx}_{safe_id}"
        mat_id = p["material_id"]
        node_entries.append((nid, safe_id, gid, mat_id))

        verts = mesh.vertices
        faces = mesh.faces
        pos_str = " ".join(f"{v[0]:.4f} {v[1]:.4f} {v[2]:.4f}" for v in verts)
        idx_str = " ".join(f"{int(f[0])} {int(f[1])} {int(f[2])}" for f in faces)
        lines.extend([
            f'    <geometry id="{gid}" name="{xml_escape(safe_id)}">',
            "      <mesh>",
            f'        <source id="{gid}_pos">',
            f'          <float_array id="{gid}_pos_arr" count="{len(verts) * 3}">{pos_str}</float_array>',
            "          <technique_common>",
            f'            <accessor source="#{gid}_pos_arr" count="{len(verts)}" stride="3">',
            '              <param name="X" type="float"/>',
            '              <param name="Y" type="float"/>',
            '              <param name="Z" type="float"/>',
            "            </accessor>",
            "          </technique_common>",
            "        </source>",
            f'        <vertices id="{gid}_verts"><input semantic="POSITION" source="#{gid}_pos"/></vertices>',
            f'        <triangles material="mat_{xml_escape(mat_id)}" count="{len(faces)}">',
            f'          <input semantic="VERTEX" source="#{gid}_verts" offset="0"/>',
            f"          <p>{idx_str}</p>",
            "        </triangles>",
            "      </mesh>",
            "    </geometry>",
        ])
    lines.append("  </library_geometries>")

    lines.extend([
        "  <library_visual_scenes>",
        '    <visual_scene id="UD_UrbanScene" name="UD_UrbanScene">',
    ])
    for nid, safe_name, gid, mat_id in node_entries:
        lines.extend([
            f'      <node id="{nid}" name="{xml_escape(safe_name)}" type="NODE">',
            f'        <instance_geometry url="#{gid}">',
            "          <bind_material>",
            "            <technique_common>",
            f'              <instance_material symbol="mat_{xml_escape(mat_id)}" target="#mat_{xml_escape(mat_id)}"/>',
            "            </technique_common>",
            "          </bind_material>",
            "        </instance_geometry>",
            "      </node>",
        ])
    lines.extend([
        "    </visual_scene>",
        "  </library_visual_scenes>",
        "  <scene>",
        '    <instance_visual_scene url="#UD_UrbanScene"/>',
        "  </scene>",
        "</COLLADA>",
    ])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Vectorized 3D Ray-Mesh Intersection (Möller-Trumbore + 3D AABB Slab Culling)
# ---------------------------------------------------------------------------

def _ray_aabb_intersect(
    origins: np.ndarray,
    inv_dirs: np.ndarray,
    bmin: np.ndarray,
    bmax: np.ndarray,
    max_t: float,
) -> np.ndarray:
    """Vectorized slab test returning boolean mask `(M,)` of rays hitting `[bmin, bmax]` in `(0, max_t)`."""
    t1 = (bmin[None, :] - origins) * inv_dirs
    t2 = (bmax[None, :] - origins) * inv_dirs
    tmin = np.maximum.reduce(np.minimum(t1, t2), axis=1)
    tmax = np.minimum.reduce(np.maximum(t1, t2), axis=1)
    return (tmax >= np.maximum(tmin, 1e-4)) & (tmin <= max_t)


def _ray_triangles_first_hit(
    origins: np.ndarray,
    dirs: np.ndarray,
    triangles: np.ndarray,
    *,
    max_t: float = 1e6,
) -> tuple[np.ndarray, np.ndarray]:
    """Exact vectorized 3D Möller-Trumbore ray-triangle intersection.

    Returns `(hit_mask (M,), min_t (M,))` where `min_t` is `inf` on miss.
    """
    m = len(origins)
    if m == 0 or len(triangles) == 0:
        return np.zeros(m, dtype=bool), np.full(m, np.inf, dtype=np.float64)

    rust_res = rust_raycast_triangles_first_hit(origins, dirs, triangles, max_t=max_t)
    if rust_res is not None:
        return rust_res

    hit_mask = np.zeros(m, dtype=bool)
    min_t = np.full(m, np.inf, dtype=np.float64)

    v0 = triangles[:, 0, :]  # (T, 3)
    e1 = triangles[:, 1, :] - v0
    e2 = triangles[:, 2, :] - v0

    # Chunk rays so memory stays tightly bounded (< 8 MB) even on dense scenes
    chunk_size = max(1, min(m, max(16, 65536 // max(1, len(triangles)))))
    for start in range(0, m, chunk_size):
        end = min(m, start + chunk_size)
        ro = origins[start:end]  # (C, 3)
        rd = dirs[start:end]     # (C, 3)

        # Broadcast (C, 1, 3) x (1, T, 3)
        h = np.cross(rd[:, None, :], e2[None, :, :])
        a = np.einsum("ij,cij->ci", e1, h)
        valid = np.abs(a) > 1e-9
        f = np.where(valid, 1.0 / np.where(valid, a, 1.0), 0.0)

        s = ro[:, None, :] - v0[None, :, :]
        u = f * np.einsum("cij,cij->ci", s, h)
        valid &= (u >= -1e-6) & (u <= 1.0 + 1e-6)

        q = np.cross(s, e1[None, :, :])
        v = f * np.einsum("cj,cij->ci", rd, q)
        valid &= (v >= -1e-6) & (u + v <= 1.0 + 1e-6)

        t = f * np.einsum("ij,cij->ci", e2, q)
        valid &= (t > 1e-4) & (t < max_t)

        t_valid = np.where(valid, t, np.inf)
        c_min = np.min(t_valid, axis=1)
        c_hit = np.isfinite(c_min)
        hit_mask[start:end] = c_hit
        min_t[start:end] = c_min

    return hit_mask, min_t


def _raycast_mesh_list_any(
    origins: np.ndarray,
    dirs: np.ndarray,
    mesh_entries: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
    *,
    max_t: float = 1e6,
    packed_tris: np.ndarray | None = None,
) -> np.ndarray:
    """Check if each ray hits ANY mesh in `mesh_entries` (`[(bmin, bmax, triangles), ...]`)."""
    m = len(origins)
    if m == 0 or (packed_tris is None and not mesh_entries):
        return np.zeros(m, dtype=bool)
    if packed_tris is not None and len(packed_tris) == 0:
        return np.zeros(m, dtype=bool)

    if is_rust_spatial_kernel_available():
        tris_all = packed_tris
        if tris_all is None:
            valid_tris = [t for _, _, t in mesh_entries if len(t) > 0]
            if not valid_tris:
                return np.zeros(m, dtype=bool)
            tris_all = valid_tris[0] if len(valid_tris) == 1 else np.concatenate(valid_tris, axis=0)
        rust_hit = rust_raycast_triangles_any(origins, dirs, tris_all, max_t=max_t)
        if rust_hit is not None:
            return rust_hit

    hit = np.zeros(m, dtype=bool)
    if not mesh_entries:
        return hit

    with np.errstate(divide="ignore", invalid="ignore"):
        inv_dirs = np.where(np.abs(dirs) > 1e-12, 1.0 / dirs, np.copysign(1e12, np.where(dirs == 0.0, 1.0, dirs)))

    for bmin, bmax, tris in mesh_entries:
        remaining = np.flatnonzero(~hit)
        if len(remaining) == 0:
            break
        cand_mask = _ray_aabb_intersect(origins[remaining], inv_dirs[remaining], bmin, bmax, max_t)
        cand_idx = remaining[cand_mask]
        if len(cand_idx) == 0:
            continue
        sub_hit, _ = _ray_triangles_first_hit(origins[cand_idx], dirs[cand_idx], tris, max_t=max_t)
        hit[cand_idx[sub_hit]] = True
    return hit


def _sample_south_facade_points_3d(
    building: dict[str, Any],
    *,
    site_lat_deg: float = 35.0,
) -> list[tuple[float, float, float]]:
    """Sample 3D equator-facing window points (podium sill + optional tower sill), nudged 0.15m outward.

    Northern/Equatorial (`site_lat_deg >= 0.0`): South-facing (`ny < -0.25`, fallback `miny - 0.15`).
    Southern (`site_lat_deg < 0.0`): North-facing (`ny > 0.25`, fallback `maxy + 0.15`).
    """
    pts: list[tuple[float, float, float]] = []
    is_south_hem = float(site_lat_deg) < 0.0

    def _add_poly_samples(poly: Polygon, z_val: float) -> None:
        p = orient(poly, sign=1.0)
        coords = list(p.exterior.coords)
        found_equatorward = False
        for i in range(len(coords) - 1):
            x0, y0 = coords[i][0], coords[i][1]
            x1, y1 = coords[i + 1][0], coords[i + 1][1]
            ex, ey = x1 - x0, y1 - y0
            seg_len = math.hypot(ex, ey)
            if seg_len < 0.5:
                continue
            nx, ny = ey / seg_len, -ex / seg_len
            if (ny > 0.25) if is_south_hem else (ny < -0.25):
                found_equatorward = True
                n_pts = max(2, min(7, int(math.ceil(seg_len / 6.0)) + 1))
                for k in range(n_pts):
                    frac = (k + 0.5) / n_pts
                    pts.append((x0 + frac * ex + 0.15 * nx, y0 + frac * ey + 0.15 * ny, z_val))
        if not found_equatorward:
            minx, miny, maxx, maxy = p.bounds
            if is_south_hem:
                pts.append(((minx + maxx) * 0.5, maxy + 0.15, z_val))
            else:
                pts.append(((minx + maxx) * 0.5, miny - 0.15, z_val))

    podium_poly = _ring_to_polygon(building.get("footprint_local_m") or [], building.get("holes_local_m"))
    if podium_poly is not None:
        sill_z = min(1.5, max(0.5, float(building.get("podium_height_m") or building.get("total_height_m") or 3.0) * 0.4))
        _add_poly_samples(podium_poly, sill_z)

    if int(building.get("tower_floors") or 0) > 0 and building.get("tower_footprint_local_m"):
        t_poly = _ring_to_polygon(building["tower_footprint_local_m"])
        if t_poly is not None:
            tower_sill_z = float(building.get("podium_height_m") or 0.0) + 1.5
            _add_poly_samples(t_poly, tower_sill_z)

    return pts


def _hemisphere_sky_rays(n_rays: int = 64) -> tuple[np.ndarray, np.ndarray]:
    """Generate uniform upper-hemisphere Fibonacci sky ray directions `(N, 3)` and Lambertian weights `(N,)`."""
    golden = (1.0 + math.sqrt(5.0)) / 2.0
    dirs = np.zeros((n_rays, 3), dtype=np.float64)
    for i in range(n_rays):
        # z uniformly in (0.06, 0.995) covers upper hemisphere above low horizon
        z = 0.06 + (i + 0.5) / n_rays * 0.935
        r = math.sqrt(max(0.0, 1.0 - z * z))
        theta = 2.0 * math.pi * i / golden
        dirs[i] = (r * math.cos(theta), r * math.sin(theta), z)
    # Lambertian cosine-zenith weighting: exact Steyn/Oke Sky View Factor weight = cos(zenith) = z
    weights = dirs[:, 2].copy()
    return dirs, weights


def raytrace_scene_3d(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    standard_day: str = "dahan",
    step_minutes: int = 15,
    required_hours: float | None = None,
    svf_grid_step_m: float = 20.0,
    view_corridor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run true 3D ray-traced GB 50180 sunlight, 3D SVF, and optional 3D view-corridor analysis."""
    doc = normalize_scene_ir(scene_ir)
    day_key = str(standard_day or "dahan").strip().lower()
    if day_key not in STANDARD_DAYS:
        raise ValueError(
            f"Unsupported standard_day: {standard_day!r} (expected one of {sorted(STANDARD_DAYS)})"
        )
    day_cfg = STANDARD_DAYS[day_key]
    if required_hours is not None:
        if isinstance(required_hours, bool):
            raise ValueError("INVALID_REQUIRED_HOURS")
        try:
            req_h = float(required_hours)
        except (TypeError, ValueError) as exc:
            raise ValueError("INVALID_REQUIRED_HOURS") from exc
        if not math.isfinite(req_h) or req_h < 0.0:
            raise ValueError("INVALID_REQUIRED_HOURS")
    else:
        req_h = float(day_cfg["default_required_hours"])
    step_min = max(5, min(60, int(step_minutes)))

    meta = doc.get("metadata") or {}
    crs_epsg = str(meta.get("crs_epsg") or "EPSG:4544")
    origin = (doc.get("transform") or {}).get("translate") or meta.get("local_origin_m") or [0.0, 0.0, 0.0]
    ox, oy = float(origin[0]), float(origin[1])
    raw_lat = meta.get("site_latitude_deg")
    site_lat = float(raw_lat) if raw_lat is not None else 30.67
    raw_lon = meta.get("site_longitude_deg")
    site_lon = float(raw_lon) if raw_lon is not None else 104.08
    hemisphere = _resolve_hemisphere(site_lat)

    buildings = doc.get("buildings") or []
    if not buildings:
        return {
            "operator_rev": RAYTRACE_3D_REV,
            "engine": "trimesh_3d_raytrace",
            "status": "insufficient_data",
            "reason_code": "NO_BUILDINGS_IN_SCENE",
            "scene_id": doc.get("scene_id"),
            "site_latitude_deg": round(site_lat, 5),
            "site_longitude_deg": round(site_lon, 5),
            "hemisphere": hemisphere,
            "standard_day": day_key,
            "required_hours": req_h,
            "step_minutes": step_min,
            "noon_solar_altitude_deg": None,
            "noon_shadow_factor": None,
            "sunlight_3d": {
                "status": "insufficient_data",
                "passed_count": 0,
                "blocked_count": 0,
                "min_sunshine_hours": None,
                "avg_sunshine_hours": None,
                "buildings": [],
            },
            "offsite_sunlight_3d": {
                "status": "insufficient_data",
                "checked_count": 0,
                "impacted_count": 0,
                "blocked_count": 0,
                "buildings": [],
            },
            "svf_3d": {
                "status": "insufficient_data",
                "sample_count": 0,
                "mean_svf": None,
                "min_svf": None,
                "max_svf": None,
                "sky_ray_count": 0,
                "points": [],
            },
            "view_corridor_3d": {
                "status": "not_requested" if view_corridor is None else "insufficient_data",
                "obstructed": False,
                "occluder_building_ids": [],
                "max_intrusion_m": 0.0,
                "hits": [],
            },
            "mesh_stats": {"node_count": 0, "mesh_count": 0, "vertex_count": 0, "face_count": 0, "building_mesh_count": 0},
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
        }

    parts, mesh_stats = _compile_scene_parts(doc)
    # Group building meshes for fast raycasting & per-building identification
    bldg_mesh_entries: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    existing_mesh_entries: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    proposed_mesh_entries: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    meshes_by_bid: dict[str, list[tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}
    for p in parts:
        bid = p.get("building_id")
        if bid is None:
            continue
        mesh = p["mesh"]
        tris = np.asarray(mesh.triangles, dtype=np.float64)
        if len(tris) == 0:
            continue
        bounds = np.asarray(mesh.bounds, dtype=np.float64)
        entry = (bounds[0], bounds[1], tris)
        bldg_mesh_entries.append(entry)
        if str(p.get("role") or "").strip().lower() == "existing":
            existing_mesh_entries.append(entry)
        else:
            proposed_mesh_entries.append(entry)
        meshes_by_bid.setdefault(str(bid), []).append(entry)

    def _pack_mesh_tris(entries: list[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> np.ndarray:
        valid = [t for _, _, t in entries if len(t) > 0]
        if not valid:
            return np.empty((0, 3, 3), dtype=np.float64)
        if len(valid) == 1:
            return np.ascontiguousarray(valid[0], dtype=np.float64)
        return np.ascontiguousarray(np.concatenate(valid, axis=0), dtype=np.float64)

    bldg_all_tris = _pack_mesh_tris(bldg_mesh_entries)
    existing_bldg_tris = _pack_mesh_tris(existing_mesh_entries)
    proposed_bldg_tris = _pack_mesh_tris(proposed_mesh_entries)

    inv = Transformer.from_crs(crs_epsg, "EPSG:4326", always_xy=True).transform
    fwd = Transformer.from_crs("EPSG:4326", crs_epsg, always_xy=True).transform

    def _local_pt_to_wgs(lx: float, ly: float) -> tuple[float, float]:
        wx, wy = inv(ox + lx, oy + ly)
        return round(float(wx), 6), round(float(wy), 6)

    def _local_poly_to_wgs_geojson(ring: list[list[float]]) -> dict[str, Any] | None:
        poly = _ring_to_polygon(ring)
        if poly is None:
            return None
        return mapping(shapely_transform(inv, affinity.translate(poly, xoff=ox, yoff=oy)))

    # ------------------------------------------------------------------
    # 1. True 3D GB 50180 Equatorward-Facade Sunlight Hours (with special_sensitive winter solstice 3.0h)
    # ------------------------------------------------------------------
    decl_deg = float(day_cfg["declination_deg"])
    noon_alt, _ = solar_position(site_lat, decl_deg, 12.0)
    noon_shadow_factor = round(1.0 / math.tan(math.radians(noon_alt)), 4) if noon_alt > 0.5 else None

    dt_h = step_min / 60.0
    if site_lat >= 0.0:
        ss_day_key = "winter_solstice_north" if day_key == "winter_solstice_north" else "dongzhi"
    else:
        ss_day_key = "winter_solstice_south"

    sun_dir_cache: dict[tuple[float, float, float], np.ndarray] = {}

    def _get_sun_dirs(eval_day_key: str) -> np.ndarray:
        ecfg = STANDARD_DAYS[eval_day_key]
        w_key = (float(ecfg["declination_deg"]), float(ecfg["window_start_h"]), float(ecfg["window_end_h"]))
        cached = sun_dir_cache.get(w_key)
        if cached is not None:
            return cached
        e_decl, e_start, e_end = w_key
        n_steps_d = max(1, int(round((e_end - e_start) / dt_h)))
        dirs_list: list[tuple[float, float, float]] = []
        for k in range(n_steps_d):
            t_h = e_start + (k + 0.5) * dt_h
            alt_deg, az_deg = solar_position(site_lat, e_decl, t_h)
            if alt_deg <= MIN_SOLAR_ALTITUDE_DEG:
                continue
            alt_r = math.radians(alt_deg)
            az_r = math.radians(az_deg)
            dirs_list.append((math.sin(az_r) * math.cos(alt_r), math.cos(az_r) * math.cos(alt_r), math.sin(alt_r)))
        arr = np.asarray(dirs_list, dtype=np.float64) if dirs_list else np.empty((0, 3), dtype=np.float64)
        sun_dir_cache[w_key] = arr
        return arr

    def _building_sensitivity(b: dict[str, Any]) -> str:
        raw = str(b.get("sensitivity") or "").strip().lower()
        if raw in ("residential", "special_sensitive", "commercial_exempt"):
            return raw
        if b.get("is_residential") is False:
            return "commercial_exempt"
        return "residential"

    def _is_exempt_building(b: dict[str, Any]) -> bool:
        return _building_sensitivity(b) == "commercial_exempt" or b.get("is_residential") is False

    proposed_bldgs = [
        b for b in buildings
        if str(b.get("role") or "proposed").strip().lower() != "existing"
    ]

    def _is_onsite_sunlight_target(b: dict[str, Any]) -> bool:
        if _is_exempt_building(b):
            return False
        return bool(b.get("is_residential"))

    if proposed_bldgs:
        targets = [b for b in proposed_bldgs if _is_onsite_sunlight_target(b)]
    else:
        targets = [b for b in buildings if _is_onsite_sunlight_target(b)]
    sunlight_rows: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    passed_count = 0
    blocked_count = 0
    polar_insuff_count = 0
    min_sun_h: float | None = None
    all_bldg_avgs: list[float] = []
    primary_polar_low = (len(_get_sun_dirs(day_key)) == 0 and noon_alt <= MIN_SOLAR_ALTITUDE_DEG)

    for b in targets:
        bid = str(b["building_id"])
        b_sens = _building_sensitivity(b)
        eval_day = ss_day_key if b_sens == "special_sensitive" else day_key
        target_req_h = max(3.0, req_h) if b_sens == "special_sensitive" else req_h
        sun_dir_arr = _get_sun_dirs(eval_day)
        n_sun = len(sun_dir_arr)
        eval_decl = float(STANDARD_DAYS[eval_day]["declination_deg"])
        eval_noon_alt, _ = solar_position(site_lat, eval_decl, 12.0)
        is_polar_low = (n_sun == 0 and eval_noon_alt <= MIN_SOLAR_ALTITUDE_DEG)

        sample_pts = _sample_south_facade_points_3d(b, site_lat_deg=site_lat)
        if is_polar_low:
            polar_insuff_count += 1
            row = {
                "building_id": bid,
                "name": b.get("name", bid),
                "role": b.get("role", "proposed"),
                "sensitivity": b_sens,
                "standard_day_evaluated": eval_day,
                "total_height_m": b.get("total_height_m"),
                "sample_point_count": len(sample_pts),
                "sunshine_hours": None,
                "avg_sunshine_hours": None,
                "max_sunshine_hours": None,
                "required_hours": target_req_h,
                "status": "insufficient_data",
                "reason_code": "POLAR_LOW_SOLAR_ALTITUDE",
            }
            sunlight_rows.append(row)
        else:
            if not sample_pts or n_sun == 0:
                sun_h, avg_h, max_h = 0.0, 0.0, 0.0
            else:
                n_pts = len(sample_pts)
                pts_arr = np.asarray(sample_pts, dtype=np.float64)
                # Tile (n_pts * n_sun, 3)
                origins = np.repeat(pts_arr, n_sun, axis=0)
                dirs = np.tile(sun_dir_arr, (n_pts, 1))
                # Cast against all building meshes (points are nudged 0.15m outward from own facade)
                blocked_mask = _raycast_mesh_list_any(
                    origins, dirs, bldg_mesh_entries, packed_tris=bldg_all_tris
                )
                blocked_2d = blocked_mask.reshape(n_pts, n_sun)
                unobstructed_counts = np.sum(~blocked_2d, axis=1)
                pt_hours = unobstructed_counts.astype(np.float64) * dt_h
                sun_h = round(float(np.min(pt_hours)), 2)
                avg_h = round(float(np.mean(pt_hours)), 2)
                max_h = round(float(np.max(pt_hours)), 2)

            b_status = "ok" if sun_h + 1e-6 >= target_req_h else "blocked"
            if b_status == "ok":
                passed_count += 1
            else:
                blocked_count += 1
            if min_sun_h is None or sun_h < min_sun_h:
                min_sun_h = sun_h
            all_bldg_avgs.append(avg_h)

            row = {
                "building_id": bid,
                "name": b.get("name", bid),
                "role": b.get("role", "proposed"),
                "sensitivity": b_sens,
                "standard_day_evaluated": eval_day,
                "total_height_m": b.get("total_height_m"),
                "sample_point_count": len(sample_pts),
                "sunshine_hours": sun_h,
                "avg_sunshine_hours": avg_h,
                "max_sunshine_hours": max_h,
                "required_hours": target_req_h,
                "status": b_status,
            }
            sunlight_rows.append(row)

        gj = _local_poly_to_wgs_geojson(b.get("footprint_local_m") or [])
        if gj is not None:
            overlay_features.append({
                "type": "Feature",
                "geometry": gj,
                "properties": {
                    "layer": "raytrace_sunlight_3d",
                    "feature_ref": f"sun3d_{bid}",
                    **row,
                },
            })

    if blocked_count > 0:
        sun_status = "blocked"
    elif polar_insuff_count > 0:
        sun_status = "insufficient_data"
    elif sunlight_rows:
        sun_status = "ok"
    else:
        sun_status = "not_applicable"
    avg_sun_h = round(sum(all_bldg_avgs) / len(all_bldg_avgs), 2) if all_bldg_avgs else None

    # ------------------------------------------------------------------
    # 1b. True 3D Two-Pass Per-Point Off-Site Sunlight Non-Worsening (`role == "existing"`)
    # ------------------------------------------------------------------
    existing_bldgs = [
        b for b in buildings
        if str(b.get("role") or "").strip().lower() == "existing"
        and not _is_exempt_building(b)
    ]
    offsite_3d_rows: list[dict[str, Any]] = []
    offsite_3d_impacted = 0
    offsite_3d_blocked = 0
    offsite_3d_polar_insuff = 0

    for b in existing_bldgs:
        bid = str(b["building_id"])
        b_sens = _building_sensitivity(b)
        eval_day = ss_day_key if b_sens == "special_sensitive" else day_key
        target_req_h = max(3.0, req_h) if b_sens == "special_sensitive" else req_h
        sun_dir_arr = _get_sun_dirs(eval_day)
        n_sun = len(sun_dir_arr)
        eval_decl = float(STANDARD_DAYS[eval_day]["declination_deg"])
        eval_noon_alt, _ = solar_position(site_lat, eval_decl, 12.0)
        is_polar_low = (n_sun == 0 and eval_noon_alt <= MIN_SOLAR_ALTITUDE_DEG)

        sample_pts = _sample_south_facade_points_3d(b, site_lat_deg=site_lat)
        if is_polar_low:
            offsite_3d_polar_insuff += 1
            offsite_3d_rows.append({
                "building_id": bid,
                "name": b.get("name", bid),
                "role": "existing",
                "sensitivity": b_sens,
                "standard_day_evaluated": eval_day,
                "total_height_m": b.get("total_height_m"),
                "sample_point_count": len(sample_pts),
                "required_hours": target_req_h,
                "baseline_hours": None,
                "post_hours": None,
                "delta_hours": None,
                "status": "insufficient_data",
                "violation_type": "POLAR_LOW_SOLAR_ALTITUDE",
            })
            continue
        if not sample_pts or n_sun == 0:
            base_pt_list: list[float] = []
            post_pt_list: list[float] = []
        else:
            n_pts = len(sample_pts)
            pts_arr = np.asarray(sample_pts, dtype=np.float64)
            origins = np.repeat(pts_arr, n_sun, axis=0)
            dirs = np.tile(sun_dir_arr, (n_pts, 1))
            # Reuse baseline ray hits: only raycast proposed meshes on rays unobstructed by existing context
            base_blocked_flat = _raycast_mesh_list_any(
                origins, dirs, existing_mesh_entries, packed_tris=existing_bldg_tris
            )
            post_blocked_flat = base_blocked_flat.copy()
            if proposed_mesh_entries:
                unblocked_idx = np.flatnonzero(~base_blocked_flat)
                if len(unblocked_idx) > 0:
                    prop_hit = _raycast_mesh_list_any(
                        origins[unblocked_idx],
                        dirs[unblocked_idx],
                        proposed_mesh_entries,
                        packed_tris=proposed_bldg_tris,
                    )
                    post_blocked_flat[unblocked_idx[prop_hit]] = True
            base_blocked = base_blocked_flat.reshape(n_pts, n_sun)
            post_blocked = post_blocked_flat.reshape(n_pts, n_sun)
            base_pt_list = (np.sum(~base_blocked, axis=1).astype(np.float64) * dt_h).tolist()
            post_pt_list = (np.sum(~post_blocked, axis=1).astype(np.float64) * dt_h).tolist()

        base_h, post_h, delta_h, impacted, r_status, v_type = _classify_offsite_point_pairs(
            base_pt_list,
            post_pt_list,
            required_hours=target_req_h,
        )
        if impacted:
            offsite_3d_impacted += 1
        if r_status == "blocked":
            offsite_3d_blocked += 1

        offsite_3d_rows.append({
            "building_id": bid,
            "name": b.get("name", bid),
            "role": "existing",
            "sensitivity": b_sens,
            "standard_day_evaluated": eval_day,
            "total_height_m": b.get("total_height_m"),
            "sample_point_count": len(sample_pts),
            "required_hours": target_req_h,
            "baseline_hours": base_h,
            "post_hours": post_h,
            "delta_hours": delta_h,
            "status": r_status,
            "violation_type": v_type,
        })

    if offsite_3d_blocked > 0:
        offsite_3d_status = "blocked"
    elif offsite_3d_polar_insuff > 0:
        offsite_3d_status = "insufficient_data"
    elif offsite_3d_rows:
        offsite_3d_status = "ok"
    else:
        offsite_3d_status = "not_applicable"

    offsite_sunlight_3d = {
        "status": offsite_3d_status,
        "checked_count": len(offsite_3d_rows),
        "impacted_count": offsite_3d_impacted,
        "blocked_count": offsite_3d_blocked,
        "buildings": offsite_3d_rows,
    }

    # ------------------------------------------------------------------
    # 2. True 3D Upper-Hemisphere Sky View Factor (SVF)
    # ------------------------------------------------------------------
    bldg_polys = [
        p for p in (_ring_to_polygon(b.get("footprint_local_m") or []) for b in buildings)
        if p is not None
    ]
    bldg_union = unary_union(bldg_polys) if bldg_polys else None

    sb = doc.get("site_boundary")
    domain_poly = _ring_to_polygon(sb["rings_local_m"][0]) if (isinstance(sb, dict) and sb.get("rings_local_m")) else None
    if domain_poly is None and bldg_union is not None:
        minx, miny, maxx, maxy = bldg_union.bounds
        domain_poly = Polygon([
            (minx - 15.0, miny - 15.0),
            (maxx + 15.0, miny - 15.0),
            (maxx + 15.0, maxy + 15.0),
            (minx - 15.0, maxy + 15.0),
        ])

    svf_points_local: list[tuple[float, float]] = []
    if domain_poly is not None:
        minx, miny, maxx, maxy = domain_poly.bounds
        step = max(4.0, float(svf_grid_step_m or 20.0))
        width = max(1.0, maxx - minx)
        depth = max(1.0, maxy - miny)
        # Keep grid bounded at <= 49 open-space samples for sub-second execution
        while (width / step) * (depth / step) > 49.0:
            step *= 1.35
        xs = np.arange(minx + step * 0.5, maxx, step)
        ys = np.arange(miny + step * 0.5, maxy, step)
        if len(xs) == 0:
            xs = np.array([(minx + maxx) * 0.5])
        if len(ys) == 0:
            ys = np.array([(miny + maxy) * 0.5])
        for gx in xs:
            for gy in ys:
                pt = Point(float(gx), float(gy))
                if not domain_poly.contains(pt):
                    continue
                if bldg_union is not None and bldg_union.contains(pt):
                    continue
                svf_points_local.append((float(gx), float(gy)))
        if not svf_points_local:
            # Guaranteed open-space fallback point just outside union centroid/south edge
            svf_points_local.append((float((minx + maxx) * 0.5), float(miny - 2.0)))

    sky_dirs, sky_weights = _hemisphere_sky_rays(64)
    total_sky_w = float(np.sum(sky_weights))
    svf_records: list[dict[str, Any]] = []
    if svf_points_local:
        n_svf = len(svf_points_local)
        n_sky = len(sky_dirs)
        svf_origins = np.repeat(
            np.array([[x, y, 1.5] for x, y in svf_points_local], dtype=np.float64),
            n_sky,
            axis=0,
        )
        svf_dirs = np.tile(sky_dirs, (n_svf, 1))
        svf_blocked = _raycast_mesh_list_any(
            svf_origins, svf_dirs, bldg_mesh_entries, packed_tris=bldg_all_tris
        ).reshape(n_svf, n_sky)
        for idx, (lx, ly) in enumerate(svf_points_local):
            unblocked_w = float(np.sum(sky_weights[~svf_blocked[idx]]))
            svf_val = round(max(0.0, min(1.0, unblocked_w / total_sky_w)), 4)
            wlon, wlat = _local_pt_to_wgs(lx, ly)
            rec = {
                "sample_id": f"svf_{idx + 1}",
                "local_m": [round(lx, 2), round(ly, 2), 1.5],
                "wgs84": [wlon, wlat],
                "svf": svf_val,
            }
            svf_records.append(rec)
            overlay_features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [wlon, wlat]},
                "properties": {
                    "layer": "raytrace_svf_point",
                    "feature_ref": rec["sample_id"],
                    "svf": svf_val,
                },
            })

    svf_vals = [r["svf"] for r in svf_records]
    svf_summary = {
        "status": "ok" if svf_vals else "insufficient_data",
        "sample_count": len(svf_vals),
        "mean_svf": round(sum(svf_vals) / len(svf_vals), 4) if svf_vals else None,
        "min_svf": round(min(svf_vals), 4) if svf_vals else None,
        "max_svf": round(max(svf_vals), 4) if svf_vals else None,
        "sky_ray_count": len(sky_dirs),
        "points": svf_records,
    }

    # ------------------------------------------------------------------
    # 3. Optional True 3D View Corridor Visibility / Occlusion Check
    # ------------------------------------------------------------------
    vc_result: dict[str, Any] = {
        "status": "not_requested",
        "obstructed": False,
        "occluder_building_ids": [],
        "max_intrusion_m": 0.0,
        "hits": [],
    }
    if isinstance(view_corridor, dict) and view_corridor:
        def _resolve_vc_point(local_key: str, wgs_key: str, default_z: float) -> np.ndarray | None:
            loc = view_corridor.get(local_key)
            if isinstance(loc, (list, tuple)) and len(loc) >= 2:
                return np.array([float(loc[0]), float(loc[1]), float(loc[2]) if len(loc) >= 3 else default_z], dtype=np.float64)
            wgs = view_corridor.get(wgs_key)
            if isinstance(wgs, (list, tuple)) and len(wgs) >= 2:
                px, py = fwd(float(wgs[0]), float(wgs[1]))
                return np.array([float(px - ox), float(py - oy), float(wgs[2]) if len(wgs) >= 3 else default_z], dtype=np.float64)
            return None

        obs = _resolve_vc_point("observer_local_m", "observer_wgs84", 1.7)
        tgt = _resolve_vc_point("target_local_m", "target_wgs84", 30.0)
        if obs is not None and tgt is not None:
            vec = tgt - obs
            dist = float(np.linalg.norm(vec))
            if dist > 1.0:
                unit_dir = vec / dist
                # Construct 5-ray bundle (center + small horizontal/vertical spread)
                horiz = np.array([-unit_dir[1], unit_dir[0], 0.0], dtype=np.float64)
                h_norm = float(np.linalg.norm(horiz))
                horiz = horiz / h_norm if h_norm > 1e-6 else np.array([1.0, 0.0, 0.0])
                spread = min(4.0, max(0.5, float(view_corridor.get("corridor_width_m") or 4.0) * 0.25))
                ray_targets = [
                    tgt,
                    tgt + horiz * spread,
                    tgt - horiz * spread,
                    tgt + np.array([0.0, 0.0, 1.0]),
                    tgt + np.array([0.0, 0.0, -0.5]),
                ]
                vc_origins = np.tile(obs[None, :], (len(ray_targets), 1))
                vc_vecs = np.array([rt - obs for rt in ray_targets], dtype=np.float64)
                vc_lens = np.linalg.norm(vc_vecs, axis=1)
                vc_dirs = vc_vecs / vc_lens[:, None]

                bldg_by_id = {str(b["building_id"]): b for b in buildings}
                hits_out: list[dict[str, Any]] = []
                occluders: list[str] = []
                max_intrusion = 0.0

                for bid, entries in meshes_by_bid.items():
                    best_t = np.inf
                    for _bmin, _bmax, tris in entries:
                        hmask, tvals = _ray_triangles_first_hit(vc_origins, vc_dirs, tris, max_t=dist - 0.5)
                        if np.any(hmask):
                            t_min = float(np.min(tvals[hmask]))
                            if 0.5 < t_min < best_t:
                                best_t = t_min
                    if math.isfinite(best_t):
                        hit_pt = obs + unit_dir * best_t
                        sight_z = float(hit_pt[2])
                        b_h = float(bldg_by_id.get(bid, {}).get("total_height_m") or 0.0)
                        intrusion = round(max(0.1, b_h - sight_z), 2)
                        max_intrusion = max(max_intrusion, intrusion)
                        occluders.append(bid)
                        hits_out.append({
                            "building_id": bid,
                            "hit_distance_m": round(best_t, 2),
                            "sightline_z_m": round(sight_z, 2),
                            "building_height_m": round(b_h, 2),
                            "intrusion_m": intrusion,
                            "hit_point_local_m": [round(float(hit_pt[0]), 2), round(float(hit_pt[1]), 2), round(sight_z, 2)],
                        })
                        b_gj = _local_poly_to_wgs_geojson(bldg_by_id[bid].get("footprint_local_m") or [])
                        if b_gj is not None:
                            overlay_features.append({
                                "type": "Feature",
                                "geometry": b_gj,
                                "properties": {
                                    "layer": "view_corridor_intrusion",
                                    "feature_ref": f"vc_intrusion_{bid}",
                                    "building_id": bid,
                                    "intrusion_m": intrusion,
                                },
                            })

                obs_w = _local_pt_to_wgs(float(obs[0]), float(obs[1]))
                tgt_w = _local_pt_to_wgs(float(tgt[0]), float(tgt[1]))
                overlay_features.append({
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": [list(obs_w), list(tgt_w)]},
                    "properties": {
                        "layer": "view_corridor_sightline",
                        "feature_ref": "view_corridor_sightline",
                        "obstructed": bool(occluders),
                        "distance_m": round(dist, 2),
                    },
                })
                vc_result = {
                    "status": "blocked" if occluders else "ok",
                    "obstructed": bool(occluders),
                    "distance_m": round(dist, 2),
                    "occluder_building_ids": sorted(occluders),
                    "max_intrusion_m": round(max_intrusion, 2),
                    "hits": hits_out,
                }

    overall_status = "ok"
    reason_code = "OK"
    if sun_status == "blocked":
        overall_status = "blocked"
        reason_code = "SUNLIGHT_3D_VIOLATION"
    elif offsite_3d_status == "blocked":
        overall_status = "blocked"
        reason_code = "OFFSITE_SUNLIGHT_3D_WORSENED"
    elif vc_result["status"] == "blocked":
        overall_status = "blocked"
        reason_code = "VIEW_CORRIDOR_3D_OBSTRUCTED"
    elif primary_polar_low or polar_insuff_count > 0 or offsite_3d_polar_insuff > 0:
        overall_status = "insufficient_data"
        reason_code = "POLAR_LOW_SOLAR_ALTITUDE"

    return {
        "operator_rev": RAYTRACE_3D_REV,
        "engine": "trimesh_3d_raytrace",
        "status": overall_status,
        "reason_code": reason_code,
        "scene_id": doc.get("scene_id"),
        "site_latitude_deg": round(site_lat, 5),
        "site_longitude_deg": round(site_lon, 5),
        "hemisphere": hemisphere,
        "standard_day": day_key,
        "standard_day_label": day_cfg["label"],
        "required_hours": req_h,
        "step_minutes": step_min,
        "noon_solar_altitude_deg": round(noon_alt, 3),
        "noon_shadow_factor": noon_shadow_factor,
        "sunlight_3d": {
            "status": sun_status,
            **(
                {"reason_code": "POLAR_LOW_SOLAR_ALTITUDE"}
                if (primary_polar_low or polar_insuff_count > 0)
                else {}
            ),
            "passed_count": passed_count,
            "blocked_count": blocked_count,
            "min_sunshine_hours": min_sun_h,
            "avg_sunshine_hours": avg_sun_h,
            "buildings": sunlight_rows,
        },
        "offsite_sunlight_3d": offsite_sunlight_3d,
        "svf_3d": svf_summary,
        "view_corridor_3d": vc_result,
        "mesh_stats": mesh_stats,
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
    }


def compare_25d_vs_3d_sunlight(
    res_25d: dict[str, Any],
    res_3d: dict[str, Any],
    *,
    tolerance_hours: float = 0.5,
) -> dict[str, Any]:
    """Compare matched building sunshine hours between Track-1 (2.5D sweep) and Track-2 (3D Trimesh raytrace)."""
    tol = max(0.0, float(tolerance_hours))
    onsite_25d: dict[str, dict[str, Any]] = {}
    offsite_25d: dict[str, dict[str, Any]] = {}
    for row in ((res_25d or {}).get("sunlight") or {}).get("buildings") or []:
        bid = str(row.get("building_id") or "").strip()
        if bid and row.get("sunshine_hours") is not None:
            onsite_25d[bid] = {"hours": float(row["sunshine_hours"]), "status": str(row.get("status") or "")}
    for row in ((res_25d or {}).get("offsite_sunlight") or {}).get("buildings") or []:
        bid = str(row.get("building_id") or "").strip()
        if bid and row.get("post_hours") is not None:
            offsite_25d[bid] = {"hours": float(row["post_hours"]), "status": str(row.get("status") or "")}

    onsite_3d: dict[str, dict[str, Any]] = {}
    offsite_3d: dict[str, dict[str, Any]] = {}
    for row in ((res_3d or {}).get("sunlight_3d") or {}).get("buildings") or []:
        bid = str(row.get("building_id") or "").strip()
        if bid and row.get("sunshine_hours") is not None:
            onsite_3d[bid] = {"hours": float(row["sunshine_hours"]), "status": str(row.get("status") or "")}
    for row in ((res_3d or {}).get("offsite_sunlight_3d") or {}).get("buildings") or []:
        bid = str(row.get("building_id") or "").strip()
        if bid and row.get("post_hours") is not None:
            offsite_3d[bid] = {"hours": float(row["post_hours"]), "status": str(row.get("status") or "")}

    matched: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    seen_ids: set[str] = set()
    for bid, rec25 in onsite_25d.items():
        rec3d = onsite_3d.get(bid) or offsite_3d.get(bid)
        if rec3d is not None:
            matched.append((bid, "onsite", rec25, rec3d))
            seen_ids.add(bid)
    for bid, rec25 in offsite_25d.items():
        if bid in seen_ids:
            continue
        rec3d = offsite_3d.get(bid) or onsite_3d.get(bid)
        if rec3d is not None:
            matched.append((bid, "offsite", rec25, rec3d))
            seen_ids.add(bid)

    if not matched:
        return {
            "status": "insufficient_data",
            "matched_building_count": 0,
            "max_abs_diff_hours": None,
            "verdict_agreement": None,
            "discrepancies": [],
            "summary": "No matched building IDs between Track-1 (2.5D) and Track-2 (3D) sunlight results.",
        }

    max_abs_diff = 0.0
    all_verdicts_agree = True
    discrepancies: list[dict[str, Any]] = []

    for bid, scope, r25, r3d in matched:
        h25 = r25["hours"]
        h3d = r3d["hours"]
        diff = round(h3d - h25, 2)
        abs_diff = round(abs(h3d - h25), 2)
        if abs_diff > max_abs_diff:
            max_abs_diff = abs_diff
        st25 = r25["status"]
        st3d = r3d["status"]
        agrees = st25 == st3d
        if not agrees:
            all_verdicts_agree = False
        if (not agrees) or (abs_diff > tol + 1e-6):
            discrepancies.append({
                "building_id": bid,
                "scope": scope,
                "hours_25d": round(h25, 2),
                "hours_3d": round(h3d, 2),
                "diff_hours": diff,
                "abs_diff_hours": abs_diff,
                "status_25d": st25,
                "status_3d": st3d,
                "verdict_agrees": agrees,
            })

    if not all_verdicts_agree:
        cmp_status = "discrepancy"
    elif discrepancies:
        cmp_status = "warning"
    else:
        cmp_status = "ok"

    summary = (
        f"Matched {len(matched)} building(s) across Track-1 (2.5D) and Track-2 (3D): "
        f"max |Δh| = {max_abs_diff:.2f}h, verdict_agreement={all_verdicts_agree}, "
        f"discrepancies={len(discrepancies)}."
    )
    return {
        "status": cmp_status,
        "matched_building_count": len(matched),
        "max_abs_diff_hours": round(max_abs_diff, 2),
        "verdict_agreement": all_verdicts_agree,
        "discrepancies": discrepancies,
        "summary": summary,
    }


def render_scene_preview_png(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    width: int = 800,
    height: int = 560,
    camera_name: str = "Birdseye_SW",
) -> bytes:
    """Deterministic pure-CPU isometric white-model PNG fallback (vision-ready when live DCC is offline)."""
    from PIL import Image, ImageDraw

    doc = normalize_scene_ir(scene_ir)
    w = max(320, min(1600, int(width)))
    h = max(240, min(1200, int(height)))
    img = Image.new("RGB", (w, h), (245, 245, 247))
    draw = ImageDraw.Draw(img)

    ext = (doc.get("metadata") or {}).get("local_extent_m") or [0.0, 0.0, 0.0, 100.0, 100.0, 20.0]
    cx = (float(ext[0]) + float(ext[3])) * 0.5
    cy = (float(ext[1]) + float(ext[4])) * 0.5
    span = max(float(ext[3]) - float(ext[0]), float(ext[4]) - float(ext[1]), 40.0)
    scale = min(w, h) * 0.55 / span

    # Camera yaw/pitch presets
    az = -math.pi * 0.25 if "SE" in camera_name else math.pi * 0.25
    pitch = 0.62 if "Top" not in camera_name else 1.48
    ca, sa = math.cos(az), math.sin(az)
    cp, sp = math.cos(pitch), math.sin(pitch)

    def _proj(x: float, y: float, z: float) -> tuple[float, float, float]:
        dx, dy = x - cx, y - cy
        rx = dx * ca - dy * sa
        ry = dx * sa + dy * ca
        sx = w * 0.5 + rx * scale
        sy = h * 0.56 - (ry * sp + z * cp) * scale
        depth = ry * cp - z * sp
        return sx, sy, depth

    def _shade(rgb: list[int], factor: float) -> tuple[int, int, int]:
        return (
            max(0, min(255, int(rgb[0] * factor))),
            max(0, min(255, int(rgb[1] * factor))),
            max(0, min(255, int(rgb[2] * factor))),
        )

    # Draw site boundary on ground
    sb = doc.get("site_boundary")
    if isinstance(sb, dict) and sb.get("rings_local_m"):
        ring = sb["rings_local_m"][0]
        pts = [(_proj(p[0], p[1], 0.0)[:2]) for p in ring]
        if len(pts) >= 3:
            draw.polygon(pts, fill=(238, 239, 242), outline=(215, 45, 55))

    # Draw green/water
    for gw in doc.get("green_water") or []:
        ring = gw.get("footprint_local_m") or []
        if len(ring) >= 3:
            mat = _material_spec("water_blue" if gw.get("kind") == "water" else "green_park")
            pts = [(_proj(p[0], p[1], 0.1)[:2]) for p in ring]
            draw.polygon(pts, fill=tuple(mat["rgb255"]), outline=(120, 140, 120))

    # Draw roads
    for rd in doc.get("roads") or []:
        ring = rd.get("polygon_local_m") or []
        if len(ring) >= 3:
            pts = [(_proj(p[0], p[1], 0.1)[:2]) for p in ring]
            draw.polygon(pts, fill=(135, 142, 152))

    # Painter's algorithm faces for buildings
    faces_to_draw: list[tuple[float, list[tuple[float, float]], tuple[int, int, int], tuple[int, int, int]]] = []

    def _add_prism(ring: list[list[float]], z0: float, z1: float, rgb: list[int]) -> None:
        if len(ring) < 3 or z1 <= z0:
            return
        pts = ring[:-1] if ring[0] == ring[-1] else ring
        n = len(pts)
        for i in range(n):
            p0 = pts[i]
            p1 = pts[(i + 1) % n]
            q0 = _proj(p0[0], p0[1], z0)
            q1 = _proj(p1[0], p1[1], z0)
            q2 = _proj(p1[0], p1[1], z1)
            q3 = _proj(p0[0], p0[1], z1)
            d = (q0[2] + q1[2] + q2[2] + q3[2]) * 0.25
            factor = 0.78 if (p1[0] - p0[0]) >= 0 else 0.66
            faces_to_draw.append((d, [q0[:2], q1[:2], q2[:2], q3[:2]], _shade(rgb, factor), (95, 102, 112)))
        top_q = [_proj(p[0], p[1], z1) for p in pts]
        d_top = sum(q[2] for q in top_q) / len(top_q) - 0.1
        faces_to_draw.append((d_top, [q[:2] for q in top_q], _shade(rgb, 1.0), (80, 86, 96)))

    for b in doc.get("buildings") or []:
        mat_rgb = _material_spec(b.get("material_id"))["rgb255"]
        ph = float(b.get("podium_height_m") or 0.0)
        th = float(b.get("tower_height_m") or 0.0)
        if ph > 0:
            _add_prism(b.get("footprint_local_m") or [], 0.0, ph, mat_rgb)
        if th > 0:
            t_rgb = _material_spec(b.get("tower_material_id"))["rgb255"]
            _add_prism(b.get("tower_footprint_local_m") or b.get("footprint_local_m") or [], ph, ph + th, t_rgb)

    faces_to_draw.sort(key=lambda item: item[0], reverse=True)
    for _, poly_pts, fill_c, out_c in faces_to_draw:
        draw.polygon(poly_pts, fill=fill_c, outline=out_c)

    # Subtle Apple-HIG header badge
    title = f"UltimateDESIGN 3D Scene · {doc.get('scene_id', '')} · {camera_name}"
    draw.rectangle([12, 12, min(w - 12, 12 + len(title) * 7 + 20), 36], fill=(255, 255, 255), outline=(210, 214, 220))
    draw.text((22, 18), title, fill=(29, 29, 31))

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
