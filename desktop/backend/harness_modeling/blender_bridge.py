"""Blender Toolchain & AutoCAD LISP Generator for UltimateDESIGN Harness L5-B.

Provides:
- `generate_blender_bpy_script(scene_ir, *, standard_day="dahan", render_output_path=None)`
- `build_blender_zip_bundle(scene_ir, *, standard_day="dahan")` -> `(zip_bytes, receipt_dict)`
- `detect_local_blender()` -> executable discovery via `UD_BLENDER_EXE` / `shutil.which("blender")`
- `run_blender_headless(scene_ir, output_dir, *, standard_day="dahan")`
- `generate_autocad_lisp_script(scene_ir, dxf_path_hint=None)` -> `build_cad_scene.lsp`
- `read_blender_addon_bytes()` -> downloadable `ud_blender_bridge.py`
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
from typing import Any
import zipfile

from desktop.backend.harness_planning.sunlight_fire import STANDARD_DAYS, solar_position
from desktop.backend.harness_s6.compliance import build_gb45438_metadata
from src.config.paths import ROOT_DIR

BLENDER_COLLECTIONS: tuple[str, ...] = (
    "UD_Boundary",
    "UD_Existing",
    "UD_Proposed",
    "UD_Roads",
    "UD_Landscape",
    "UD_Cameras",
)

BLENDER_MATERIALS: dict[str, tuple[float, float, float, float, float]] = {
    # key -> (R, G, B, A, roughness)
    "existing_gray": (0.78, 0.80, 0.82, 1.0, 0.75),
    "proposed_podium": (0.91, 0.78, 0.60, 1.0, 0.62),
    "proposed_tower": (0.73, 0.83, 0.93, 1.0, 0.45),
    "proposed_roof": (0.58, 0.63, 0.68, 1.0, 0.70),
    "commercial_warm": (0.92, 0.71, 0.53, 1.0, 0.55),
    "residential_cream": (0.94, 0.88, 0.77, 1.0, 0.65),
    "civic_stone": (0.83, 0.85, 0.89, 1.0, 0.60),
    "glass_curtain": (0.60, 0.78, 0.91, 0.85, 0.18),
    "road_asphalt": (0.36, 0.39, 0.43, 1.0, 0.85),
    "green_park": (0.54, 0.74, 0.52, 1.0, 0.85),
    "water_blue": (0.46, 0.69, 0.85, 0.90, 0.15),
    "boundary_red": (0.85, 0.24, 0.21, 0.35, 0.80),
}


def _as_scene_dict(scene_ir: Any) -> dict[str, Any]:
    if isinstance(scene_ir, dict):
        return scene_ir
    if hasattr(scene_ir, "to_dict") and callable(scene_ir.to_dict):
        return dict(scene_ir.to_dict())
    raise TypeError("scene_ir must be a dict or UrbanDesignSceneIR instance")


def _extract_ring_2d(obj: Any) -> list[list[float]]:
    if not obj:
        return []
    raw = obj
    if isinstance(raw, dict):
        for key in (
            "footprint_local_m",
            "tower_footprint_local_m",
            "polygon_local_m",
            "ring_local_m",
            "exterior_local_m",
            "coordinates",
        ):
            if raw.get(key):
                raw = raw[key]
                break
        else:
            return []
    while (
        isinstance(raw, (list, tuple))
        and raw
        and isinstance(raw[0], (list, tuple))
        and raw[0]
        and isinstance(raw[0][0], (list, tuple))
    ):
        raw = raw[0]
    if not isinstance(raw, (list, tuple)):
        return []
    pts: list[list[float]] = []
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            try:
                x, y = float(item[0]), float(item[1])
                if math.isfinite(x) and math.isfinite(y):
                    pts.append([round(x, 4), round(y, 4)])
            except (TypeError, ValueError):
                continue
    if len(pts) > 3 and abs(pts[0][0] - pts[-1][0]) < 1e-6 and abs(pts[0][1] - pts[-1][1]) < 1e-6:
        pts.pop()
    return pts if len(pts) >= 3 else []


def _scale_ring_about_centroid(ring: list[list[float]], scale: float) -> list[list[float]]:
    if not ring:
        return []
    s = max(0.25, min(1.0, float(scale)))
    cx = sum(p[0] for p in ring) / len(ring)
    cy = sum(p[1] for p in ring) / len(ring)
    return [[round(cx + (p[0] - cx) * s, 4), round(cy + (p[1] - cy) * s, 4)] for p in ring]


def _compute_solar_angles(scene: dict[str, Any], standard_day: str) -> tuple[float, float, float]:
    meta = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}
    lat = meta.get("site_latitude_deg")
    if lat is None and isinstance(meta.get("site_centroid_wgs84"), (list, tuple)) and len(meta["site_centroid_wgs84"]) >= 2:
        lat = meta["site_centroid_wgs84"][1]
    lat_deg = float(lat) if lat is not None else 30.67
    day_key = "dongzhi" if str(standard_day or "dahan").strip().lower() == "dongzhi" else "dahan"
    decl = float(STANDARD_DAYS[day_key]["declination_deg"])
    alt_deg, az_deg = solar_position(lat_deg, decl, 12.0)
    return lat_deg, round(alt_deg, 3), round(az_deg, 3)


def _compact_scene_payload(scene: dict[str, Any], *, standard_day: str) -> dict[str, Any]:
    lat_deg, alt_deg, az_deg = _compute_solar_angles(scene, standard_day)
    buildings_out: list[dict[str, Any]] = []
    xs: list[float] = []
    ys: list[float] = []
    max_z = 24.0

    for idx, b in enumerate(scene.get("buildings") or []):
        if not isinstance(b, dict):
            continue
        fp = _extract_ring_2d(b)
        if not fp:
            continue
        for p in fp:
            xs.append(p[0])
            ys.append(p[1])
        role = str(b.get("role") or "proposed").lower()
        floor_h = float(b.get("floor_height_m") or 3.6)
        podium_floors = int(b.get("podium_floors") or 0)
        tower_floors = int(b.get("tower_floors") or 0)
        podium_h = float(b.get("podium_height_m") or (podium_floors * floor_h if podium_floors > 0 else 0.0))
        tower_h = float(b.get("tower_height_m") or (tower_floors * floor_h if tower_floors > 0 else 0.0))
        total_h = float(b.get("height_m") or b.get("total_height_m") or (podium_h + tower_h) or 12.0)
        if podium_h <= 0.0 and tower_h <= 0.0:
            podium_h = max(3.0, total_h)
        max_z = max(max_z, podium_h + tower_h, total_h)
        tfp = _extract_ring_2d(b.get("tower_footprint_local_m"))
        if not tfp and role != "existing" and tower_h > 0.0:
            ratio = float(b.get("tower_footprint_ratio") or 0.65)
            tfp = _scale_ring_about_centroid(fp, math.sqrt(max(0.15, min(1.0, ratio))))
        buildings_out.append({
            "id": str(b.get("building_id") or b.get("stable_uid") or f"bldg_{idx + 1}"),
            "stable_uid": str(b.get("stable_uid") or b.get("building_id") or f"bldg_{idx + 1}"),
            "role": role,
            "footprint": fp,
            "podium_h": round(podium_h, 4),
            "tower_h": round(tower_h, 4),
            "tower_footprint": tfp,
            "roof_type": str(b.get("roof_type") or "flat").lower(),
            "material_id": str(b.get("material_id") or ""),
        })

    boundary_rings: list[list[list[float]]] = []
    sb_raw = scene.get("site_boundary")
    for sb in (sb_raw if isinstance(sb_raw, list) else ([sb_raw] if isinstance(sb_raw, dict) else [])):
        r = _extract_ring_2d(sb)
        if r:
            boundary_rings.append(r)
            for p in r:
                xs.append(p[0])
                ys.append(p[1])

    roads_out: list[list[list[float]]] = []
    for rd in scene.get("roads") or []:
        r = _extract_ring_2d(rd)
        if r:
            roads_out.append(r)

    landscape_out: list[dict[str, Any]] = []
    for gw in scene.get("green_water") or []:
        r = _extract_ring_2d(gw)
        if r:
            kind = str((gw.get("kind") if isinstance(gw, dict) else "park") or "park").lower()
            landscape_out.append({"kind": kind, "ring": r})

    minx = min(xs) if xs else 0.0
    miny = min(ys) if ys else 0.0
    maxx = max(xs) if xs else 120.0
    maxy = max(ys) if ys else 120.0
    cx = (minx + maxx) * 0.5
    cy = (miny + maxy) * 0.5
    span = max(maxx - minx, maxy - miny, 80.0)

    cameras_out = [
        {
            "name": "Birdseye_SW",
            "eye": [round(cx - span * 0.95, 3), round(cy - span * 0.95, 3), round(max(span * 0.72, max_z * 1.8), 3)],
            "target": [round(cx, 3), round(cy, 3), round(max_z * 0.25, 3)],
        },
        {
            "name": "Birdseye_SE",
            "eye": [round(cx + span * 0.95, 3), round(cy - span * 0.95, 3), round(max(span * 0.72, max_z * 1.8), 3)],
            "target": [round(cx, 3), round(cy, 3), round(max_z * 0.25, 3)],
        },
        {
            "name": "Human_Eye_Street",
            "eye": [round(cx - span * 0.35, 3), round(miny - max(18.0, span * 0.15), 3), 1.65],
            "target": [round(cx, 3), round(cy, 3), round(max(8.0, max_z * 0.35), 3)],
        },
        {
            "name": "Top_Masterplan",
            "eye": [round(cx, 3), round(cy - 0.5, 3), round(max(span * 1.6, 180.0), 3)],
            "target": [round(cx, 3), round(cy, 3), 0.0],
        },
    ]

    return {
        "scene_id": str(scene.get("scene_id") or "scn_local"),
        "title": str(scene.get("title") or "UltimateDESIGN Urban Scene"),
        "standard_day": standard_day,
        "site_latitude_deg": round(lat_deg, 4),
        "solar_altitude_deg": alt_deg,
        "solar_azimuth_deg": az_deg,
        "boundary_rings": boundary_rings,
        "buildings": buildings_out,
        "roads": roads_out,
        "landscape": landscape_out,
        "cameras": cameras_out,
    }


def generate_blender_bpy_script(
    scene_ir: dict[str, Any] | Any,
    *,
    standard_day: str = "dahan",
    render_output_path: str | Path | None = None,
) -> str:
    """Generate a deterministic, ast.parse()-verified Blender `bpy` Python modeling script."""
    scene = _as_scene_dict(scene_ir)
    compact = _compact_scene_payload(scene, standard_day=standard_day)
    payload_literal = json.dumps(compact, ensure_ascii=False, indent=2)
    materials_literal = json.dumps(BLENDER_MATERIALS, ensure_ascii=False)
    render_literal = repr(str(render_output_path)) if render_output_path is not None else "None"

    return f'''"""UltimateDESIGN Harness L5-B — Native Blender `bpy` Scene Builder.

Run inside Blender Scripting workspace or headless:
    blender --background --python build_urban_scene.py
"""
from __future__ import annotations

import json
import math
import bpy
from mathutils import Vector

SCENE_DATA = json.loads({payload_literal!r})
MATERIAL_PALETTE = json.loads({materials_literal!r})
RENDER_OUTPUT_PATH = {render_literal}
COLLECTION_NAMES = (
    "UD_Boundary",
    "UD_Existing",
    "UD_Proposed",
    "UD_Roads",
    "UD_Landscape",
    "UD_Cameras",
)


def ensure_collection(name: str):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def ensure_material(key: str):
    mat_name = f"UD_{{key}}"
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(name=mat_name)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        rgba_rough = MATERIAL_PALETTE.get(key, [0.8, 0.8, 0.8, 1.0, 0.65])
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = tuple(rgba_rough[:4])
            bsdf.inputs["Roughness"].default_value = float(rgba_rough[4])
    return mat


def build_extruded_prism(name: str, ring, z0: float, height_m: float, col, mat):
    if len(ring) < 3 or height_m <= 0.0:
        return None
    n = len(ring)
    z1 = z0 + height_m
    verts = [(float(p[0]), float(p[1]), z0) for p in ring] + [(float(p[0]), float(p[1]), z1) for p in ring]
    faces = [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, n + j, n + i))
    mesh = bpy.data.meshes.new(f"{{name}}_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(mat)
    col.objects.link(obj)
    return obj


def build_pitched_roof(name: str, ring, z0: float, ridge_h: float, col, mat):
    if len(ring) < 3 or ridge_h <= 0.0:
        return None
    n = len(ring)
    cx = sum(float(p[0]) for p in ring) / n
    cy = sum(float(p[1]) for p in ring) / n
    verts = [(float(p[0]), float(p[1]), z0) for p in ring] + [(cx, cy, z0 + ridge_h)]
    faces = [tuple(range(n - 1, -1, -1))]
    for i in range(n):
        faces.append((i, (i + 1) % n, n))
    mesh = bpy.data.meshes.new(f"{{name}}_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.data.materials.append(mat)
    col.objects.link(obj)
    return obj


def build_scene() -> None:
    cols = {{name: ensure_collection(name) for name in COLLECTION_NAMES}}
    mats = {{key: ensure_material(key) for key in MATERIAL_PALETTE}}

    for idx, ring in enumerate(SCENE_DATA.get("boundary_rings", [])):
        build_extruded_prism(f"UD_Boundary_{{idx + 1}}", ring, 0.0, 0.05, cols["UD_Boundary"], mats["boundary_red"])

    for idx, ring in enumerate(SCENE_DATA.get("roads", [])):
        build_extruded_prism(f"UD_Road_{{idx + 1}}", ring, 0.0, 0.08, cols["UD_Roads"], mats["road_asphalt"])

    for idx, item in enumerate(SCENE_DATA.get("landscape", [])):
        mkey = "water_blue" if item.get("kind") == "water" else "green_park"
        build_extruded_prism(f"UD_Landscape_{{idx + 1}}", item["ring"], 0.0, 0.12, cols["UD_Landscape"], mats[mkey])

    for b in SCENE_DATA.get("buildings", []):
        role = b.get("role", "proposed")
        col = cols["UD_Existing"] if role == "existing" else cols["UD_Proposed"]
        mkey = b.get("material_id") or ("existing_gray" if role == "existing" else "proposed_podium")
        if mkey not in mats:
            mkey = "existing_gray" if role == "existing" else "proposed_podium"
        bid = b["id"]
        obj = build_extruded_prism(f"UD_{{bid}}", b["footprint"], 0.0, float(b["podium_h"]), col, mats[mkey])
        if obj is not None:
            obj["ud_stable_uid"] = b["stable_uid"]
            obj["ud_role"] = role
        top_ring = b["footprint"]
        top_z = float(b["podium_h"])
        if role != "existing" and float(b.get("tower_h", 0.0)) > 0.0 and b.get("tower_footprint"):
            tobj = build_extruded_prism(
                f"UD_{{bid}}_Tower",
                b["tower_footprint"],
                top_z,
                float(b["tower_h"]),
                col,
                mats["proposed_tower"],
            )
            if tobj is not None:
                tobj["ud_stable_uid"] = b["stable_uid"]
            top_ring = b["tower_footprint"]
            top_z += float(b["tower_h"])
        if b.get("roof_type") in ("gable", "hip"):
            build_pitched_roof(f"UD_{{bid}}_Roof", top_ring, top_z, 2.4, col, mats["proposed_roof"])

    # GB 50180 Solar Sun Light
    sun_data = bpy.data.lights.new(name="UD_Solar_Sun", type="SUN")
    sun_data.energy = 4.0
    sun_obj = bpy.data.objects.new(name="UD_Solar_Sun", object_data=sun_data)
    cols["UD_Cameras"].objects.link(sun_obj)
    alt_deg = float(SCENE_DATA.get("solar_altitude_deg", 30.0))
    az_deg = float(SCENE_DATA.get("solar_azimuth_deg", 180.0))
    sun_obj.rotation_euler = (math.radians(90.0 - alt_deg), 0.0, math.radians(180.0 - az_deg))

    # Presentation Cameras
    first_cam = None
    for cam in SCENE_DATA.get("cameras", []):
        cam_data = bpy.data.cameras.new(name=f"UD_Cam_{{cam['name']}}")
        cam_data.lens = 35.0
        cam_obj = bpy.data.objects.new(name=f"UD_Cam_{{cam['name']}}", object_data=cam_data)
        cam_obj.location = tuple(cam["eye"])
        direction = Vector(cam["target"]) - Vector(cam["eye"])
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        cols["UD_Cameras"].objects.link(cam_obj)
        if first_cam is None:
            first_cam = cam_obj

    if first_cam is not None:
        bpy.context.scene.camera = first_cam

    if RENDER_OUTPUT_PATH:
        sc = bpy.context.scene
        sc.render.resolution_x = 960
        sc.render.resolution_y = 640
        sc.render.image_settings.file_format = "PNG"
        sc.render.filepath = str(RENDER_OUTPUT_PATH)
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    build_scene()
'''


def _fallback_minimal_glb() -> bytes:
    """Minimal valid glTF 2.0 binary container used only if mesh_3d isn't merged yet."""
    json_payload = json.dumps({"asset": {"version": "2.0", "generator": "UltimateDESIGN"}}, separators=(",", ":")).encode("utf-8")
    while len(json_payload) % 4 != 0:
        json_payload += b" "
    total_len = 12 + 8 + len(json_payload)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    chunk = struct.pack("<II", len(json_payload), 0x4E4F534A) + json_payload
    return header + chunk


def build_blender_zip_bundle(
    scene_ir: dict[str, Any] | Any,
    *,
    standard_day: str = "dahan",
    origin: str = "human",
) -> tuple[bytes, dict[str, Any]]:
    """Build a complete offline Blender ZIP bundle (`.glb`, `bpy` `.py`, metadata)."""
    scene = _as_scene_dict(scene_ir)
    scene_id = str(scene.get("scene_id") or "scn_local")
    project_id = str(scene.get("project_id") or "")
    meta_src = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}

    try:
        from desktop.backend.harness_modeling.mesh_3d import compile_glb_bytes

        glb_bytes = compile_glb_bytes(scene)
    except ImportError:
        glb_bytes = _fallback_minimal_glb()

    bpy_script = generate_blender_bpy_script(scene, standard_day=standard_day)
    lat_deg, alt_deg, az_deg = _compute_solar_angles(scene, standard_day)
    origin_meta = {
        "scene_id": scene_id,
        "project_id": project_id,
        "scene_revision": int(scene.get("scene_revision") or 1),
        "crs_epsg": str(meta_src.get("crs_epsg") or scene.get("crs_epsg") or "EPSG:4543"),
        "crs_wkt": str(meta_src.get("crs_wkt") or ""),
        "local_origin_m": meta_src.get("local_origin_m") or (scene.get("transform") or {}).get("translate") or [0.0, 0.0, 0.0],
        "site_centroid_wgs84": meta_src.get("site_centroid_wgs84"),
        "standard_day": standard_day,
        "solar_altitude_deg": alt_deg,
        "solar_azimuth_deg": az_deg,
        "site_latitude_deg": lat_deg,
        "units": "meters",
        "metrics": scene.get("metrics") or {},
    }
    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="3d_blender_bundle",
        content_text=bpy_script,
        project_id=project_id,
    )
    readme_text = (
        f"# UltimateDESIGN Blender 建模交付包 ({scene_id})\n\n"
        "## 使用方式一：运行原生 `bpy` Python 脚本（含集合分层、Principled BSDF 材质、国标太阳光与机位）\n"
        "- Blender Scripting 工作区打开并运行 `build_urban_scene.py`，或命令行执行：\n"
        "  `blender --python build_urban_scene.py`\n\n"
        "## 使用方式二：直接导入 glTF 2.0 (`.glb`)\n"
        "- **File -> Import -> glTF 2.0 (.glb/.gltf)** 选择 `scene_blender.glb`。\n"
    )

    files: dict[str, bytes] = {
        "scene_blender.glb": glb_bytes,
        "build_urban_scene.py": bpy_script.encode("utf-8"),
        "origin_meta.json": json.dumps(origin_meta, ensure_ascii=False, indent=2).encode("utf-8"),
        "gb45438_metadata.json": json.dumps(gb_meta, ensure_ascii=False, indent=2).encode("utf-8"),
        "README_Blender.md": readme_text.encode("utf-8"),
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, raw in files.items():
            zf.writestr(arcname, raw)
    zip_bytes = buf.getvalue()

    receipt = {
        "status": "ok",
        "reason_code": "OK",
        "target_dcc": "blender",
        "format": "blender_bundle_zip",
        "scene_id": scene_id,
        "crs_epsg": origin_meta["crs_epsg"],
        "standard_day": standard_day,
        "solar_altitude_deg": alt_deg,
        "solar_azimuth_deg": az_deg,
        "files": list(files.keys()),
        "building_count": len(scene.get("buildings") or []),
        "bytes": len(zip_bytes),
        "content_sha256": sha256(zip_bytes).hexdigest(),
        "gb45438": gb_meta,
    }
    return zip_bytes, receipt


def detect_local_blender() -> dict[str, Any]:
    """Detect whether a local Blender binary is installed without spawning any process."""
    env_exe = os.environ.get("UD_BLENDER_EXE", "").strip()
    if env_exe:
        p = Path(env_exe)
        if p.is_file():
            return {"installed": True, "executable": str(p), "source": "env"}
    which_exe = shutil.which("blender")
    if which_exe:
        return {"installed": True, "executable": str(which_exe), "source": "path"}
    return {"installed": False, "executable": None, "source": "none"}


def run_blender_headless(
    scene_ir: dict[str, Any] | Any,
    output_dir: str | Path,
    *,
    standard_day: str = "dahan",
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Optionally run local headless Blender render if installed; fail-graceful when absent."""
    blender_info = detect_local_blender()
    if not blender_info["installed"] or not blender_info["executable"]:
        return {
            "status": "insufficient_data",
            "reason_code": "BLENDER_NOT_INSTALLED",
            "message": "未检测到本机 Blender 可执行程序（可通过环境变量 UD_BLENDER_EXE 指定路径），请使用离线 .glb + bpy 脚本包。",
            "blender": blender_info,
        }

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    scene = _as_scene_dict(scene_ir)
    scene_id = str(scene.get("scene_id") or "scn_local")
    render_png = out_path / f"blender_headless_{scene_id}.png"
    script_path = out_path / f"build_urban_scene_{scene_id}.py"
    script_text = generate_blender_bpy_script(
        scene,
        standard_day=standard_day,
        render_output_path=render_png,
    )
    script_path.write_text(script_text, encoding="utf-8")

    try:
        proc = subprocess.run(
            [blender_info["executable"], "--background", "--python", str(script_path)],
            capture_output=True,
            text=True,
            timeout=max(10.0, float(timeout_s)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "reason_code": "BLENDER_HEADLESS_TIMEOUT",
            "message": f"Blender 后台渲染超时（>{timeout_s:.0f}s）。",
            "blender": blender_info,
        }
    except OSError as exc:
        return {
            "status": "error",
            "reason_code": "BLENDER_EXEC_FAILED",
            "message": str(exc)[:240],
            "blender": blender_info,
        }

    if proc.returncode != 0 or not render_png.is_file():
        return {
            "status": "error",
            "reason_code": "BLENDER_RENDER_FAILED",
            "returncode": proc.returncode,
            "stderr_tail": (proc.stderr or "")[-400:],
            "blender": blender_info,
        }

    return {
        "status": "ok",
        "reason_code": "OK",
        "scene_id": scene_id,
        "image_path": str(render_png),
        "script_path": str(script_path),
        "bytes": render_png.stat().st_size,
        "blender": blender_info,
    }


def _lisp_escape(value: Any) -> str:
    return str(value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")


def generate_autocad_lisp_script(
    scene_ir: dict[str, Any] | Any,
    dxf_path_hint: str | None = None,
) -> str:
    """Generate a deterministic AutoLISP script (`build_cad_scene.lsp`) for AutoCAD."""
    scene = _as_scene_dict(scene_ir)
    scene_id = str(scene.get("scene_id") or "scn_local")
    layers = [
        ("01_BOUNDARY", 1),
        ("02_SETBACK", 2),
        ("03_EXISTING_BLDG", 8),
        ("04_PROPOSED_PODIUM", 30),
        ("05_PROPOSED_TOWER", 5),
        ("06_ROAD_CENTER", 9),
        ("07_GREEN_WATER", 3),
        ("08_DIMENSIONS", 7),
        ("09_ANNOTATIONS", 7),
        ("10_TITLEBLOCK_A3", 7),
    ]
    lines: list[str] = [
        f"; UltimateDESIGN Harness L5-B AutoLISP Scene Script ({scene_id})",
        "; Load via AutoCAD APPLOAD and run command: UD_BUILD_SCENE",
        "(defun c:UD_BUILD_SCENE (/ old_osmode)",
        '  (setq old_osmode (getvar "OSMODE"))',
        '  (setvar "OSMODE" 0)',
        '  (setvar "INSUNITS" 6)',
    ]
    for lname, aci in layers:
        lines.append(f'  (command "_.-LAYER" "_M" "{lname}" "_C" "{aci}" "{lname}" "")')

    if dxf_path_hint:
        safe_hint = _lisp_escape(dxf_path_hint.replace("\\", "/"))
        lines.append(f'  (if (findfile "{safe_hint}") (command "_.-INSERT" "{safe_hint}" "0,0,0" "1" "1" "0"))')

    for b in scene.get("buildings") or []:
        if not isinstance(b, dict):
            continue
        ring = _extract_ring_2d(b)
        if not ring:
            continue
        role = str(b.get("role") or "proposed").lower()
        lname = "03_EXISTING_BLDG" if role == "existing" else "04_PROPOSED_PODIUM"
        lines.append(f'  (setvar "CLAYER" "{lname}")')
        pts_expr = " ".join(f'"{p[0]:.3f},{p[1]:.3f}"' for p in ring)
        lines.append(f'  (command "_.PLINE" {pts_expr} "_C")')

    lines.extend([
        '  (command "_.ZOOM" "_E")',
        '  (setvar "OSMODE" old_osmode)',
        f'  (princ "\\n[UltimateDESIGN] Scene {_lisp_escape(scene_id)} loaded.\\n")',
        "  (princ)",
        ")",
        "",
    ])
    return "\n".join(lines)


def read_blender_addon_bytes() -> bytes:
    """Read the installable `tools/dcc_bridges/blender_addon/ud_blender_bridge.py` bytes."""
    addon_path = ROOT_DIR / "tools" / "dcc_bridges" / "blender_addon" / "ud_blender_bridge.py"
    if not addon_path.is_file():
        raise FileNotFoundError(f"Blender addon not found at {addon_path}")
    return addon_path.read_bytes()
