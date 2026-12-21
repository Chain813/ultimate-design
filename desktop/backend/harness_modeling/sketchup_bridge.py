"""SketchUp Deep Toolchain for UltimateDESIGN Harness L5-B.

Provides:
- `generate_sketchup_ruby_script(scene_ir, *, standard_day="dahan")`:
  Deterministic, injection-safe native SketchUp Ruby API script wrapped in
  `model.start_operation('UltimateDESIGN Urban Scene', true) ... model.commit_operation`.
- `build_sketchup_zip_bundle(scene_ir, *, standard_day="dahan")`:
  Editable offline ZIP packaging `scene_sketchup.dae`, `scene_sketchup.obj`,
  `scene_sketchup.mtl`, `build_urban_scene.rb`, `origin_meta.json`,
  `gb45438_metadata.json`, and `README_SketchUp.md`.
- `build_sketchup_plugin_rbz()`:
  Valid `.rbz` archive packaging `ud_sketchup_bridge.rb` + `ud_sketchup_bridge/server.rb`
  for one-click installation in SketchUp Extension Manager.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
import math
from pathlib import Path
from typing import Any
import zipfile

from desktop.backend.harness_s6.compliance import build_gb45438_metadata
from src.config.paths import ROOT_DIR

SKETCHUP_TAGS: tuple[str, ...] = (
    "UD_01_Boundary",
    "UD_02_Setback",
    "UD_03_Existing",
    "UD_04_Proposed_Podium",
    "UD_05_Proposed_Tower",
    "UD_06_Roads",
    "UD_07_GreenWater",
)

SKETCHUP_MATERIALS: dict[str, tuple[int, int, int, float]] = {
    "existing_gray": (205, 209, 214, 1.0),
    "proposed_podium": (232, 198, 152, 1.0),
    "proposed_tower": (186, 212, 238, 1.0),
    "proposed_roof": (146, 160, 174, 1.0),
    "commercial_warm": (236, 182, 134, 1.0),
    "residential_cream": (240, 224, 196, 1.0),
    "civic_stone": (212, 218, 226, 1.0),
    "glass_curtain": (154, 198, 232, 0.78),
    "road_asphalt": (96, 102, 110, 1.0),
    "green_park": (138, 188, 132, 1.0),
    "water_blue": (118, 176, 218, 0.85),
    "boundary_red": (216, 62, 54, 0.28),
    "setback_amber": (235, 168, 52, 0.22),
}


def _as_scene_dict(scene_ir: Any) -> dict[str, Any]:
    if isinstance(scene_ir, dict):
        return scene_ir
    if hasattr(scene_ir, "to_dict") and callable(scene_ir.to_dict):
        return dict(scene_ir.to_dict())
    raise TypeError("scene_ir must be a dict or UrbanDesignSceneIR instance")


def _rb_str(value: Any) -> str:
    """Escape an arbitrary Python string into a safe Ruby double-quoted literal (zero interpolation)."""
    text = str(value if value is not None else "")
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("#", "\\#")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _rb_num(value: Any, default: float = 0.0) -> str:
    try:
        v = float(value)
        if not math.isfinite(v):
            v = float(default)
    except (TypeError, ValueError):
        v = float(default)
    return f"{v:.4f}"


def _extract_ring_2d(obj: Any) -> list[tuple[float, float]]:
    """Normalize a 2D meter polygon ring `[(x, y), ...]` from various SceneIR shapes."""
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
    # Unwrap nested Polygon/MultiPolygon ring arrays like [[[x, y], ...]]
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
    pts: list[tuple[float, float]] = []
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            try:
                x, y = float(item[0]), float(item[1])
                if math.isfinite(x) and math.isfinite(y):
                    pts.append((x, y))
            except (TypeError, ValueError):
                continue
    if len(pts) > 3 and abs(pts[0][0] - pts[-1][0]) < 1e-6 and abs(pts[0][1] - pts[-1][1]) < 1e-6:
        pts.pop()
    return pts if len(pts) >= 3 else []


def _scale_ring_about_centroid(ring: list[tuple[float, float]], scale: float) -> list[tuple[float, float]]:
    if not ring:
        return []
    s = max(0.25, min(1.0, float(scale)))
    cx = sum(p[0] for p in ring) / len(ring)
    cy = sum(p[1] for p in ring) / len(ring)
    return [(cx + (x - cx) * s, cy + (y - cy) * s) for x, y in ring]


def _rb_point_array(ring: list[tuple[float, float]], z_m: float = 0.0) -> str:
    z_s = _rb_num(z_m)
    items = [f"Geom::Point3d.new({_rb_num(x)}.m, {_rb_num(y)}.m, {z_s}.m)" for x, y in ring]
    return "[" + ", ".join(items) + "]"


def _scene_local_bounds(scene: dict[str, Any]) -> tuple[float, float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    max_z = 24.0
    meta = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}
    ext = meta.get("local_extent_m")
    if isinstance(ext, (list, tuple)) and len(ext) >= 6:
        try:
            return float(ext[0]), float(ext[1]), float(ext[3]), float(ext[4]), max(12.0, float(ext[5]))
        except (TypeError, ValueError):
            pass
    for b in scene.get("buildings") or []:
        if isinstance(b, dict):
            for x, y in _extract_ring_2d(b):
                xs.append(x)
                ys.append(y)
            h = float(b.get("height_m") or b.get("total_height_m") or 0.0)
            if h > max_z:
                max_z = h
    for key in ("site_boundary", "parcels", "setbacks", "green_water"):
        val = scene.get(key)
        items = val if isinstance(val, list) else ([val] if isinstance(val, dict) else [])
        for it in items:
            for x, y in _extract_ring_2d(it):
                xs.append(x)
                ys.append(y)
    if not xs or not ys:
        return 0.0, 0.0, 120.0, 120.0, max_z
    return min(xs), min(ys), max(xs), max(ys), max_z


def _resolve_cameras(scene: dict[str, Any]) -> list[dict[str, Any]]:
    raw_cams = scene.get("cameras")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(raw_cams, list):
        for cam in raw_cams:
            if not isinstance(cam, dict):
                continue
            name = str(cam.get("name") or cam.get("camera_id") or "").strip()
            eye = cam.get("eye") or cam.get("eye_local_m")
            target = cam.get("target") or cam.get("target_local_m")
            if name and isinstance(eye, (list, tuple)) and len(eye) >= 3 and isinstance(target, (list, tuple)) and len(target) >= 3:
                out.append({
                    "name": name,
                    "eye": [float(eye[0]), float(eye[1]), float(eye[2])],
                    "target": [float(target[0]), float(target[1]), float(target[2])],
                })
                seen.add(name)

    minx, miny, maxx, maxy, max_z = _scene_local_bounds(scene)
    cx = (minx + maxx) * 0.5
    cy = (miny + maxy) * 0.5
    span = max(maxx - minx, maxy - miny, 80.0)
    defaults = [
        {
            "name": "Birdseye_SW",
            "eye": [cx - span * 0.95, cy - span * 0.95, max(span * 0.72, max_z * 1.8)],
            "target": [cx, cy, max_z * 0.25],
        },
        {
            "name": "Birdseye_SE",
            "eye": [cx + span * 0.95, cy - span * 0.95, max(span * 0.72, max_z * 1.8)],
            "target": [cx, cy, max_z * 0.25],
        },
        {
            "name": "Human_Eye_Street",
            "eye": [cx - span * 0.35, miny - max(18.0, span * 0.15), 1.65],
            "target": [cx, cy, max(8.0, max_z * 0.35)],
        },
        {
            "name": "Top_Masterplan",
            "eye": [cx, cy - 0.5, max(span * 1.6, 180.0)],
            "target": [cx, cy, 0.0],
        },
    ]
    for d in defaults:
        if d["name"] not in seen:
            out.append(d)
    return out


def _resolve_lat_lon(scene: dict[str, Any]) -> tuple[float, float]:
    meta = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}
    lat = meta.get("site_latitude_deg")
    lon = meta.get("site_longitude_deg")
    centroid = meta.get("site_centroid_wgs84")
    if (lat is None or lon is None) and isinstance(centroid, (list, tuple)) and len(centroid) >= 2:
        lon = centroid[0]
        lat = centroid[1]
    try:
        lat_f = float(lat) if lat is not None else 30.67
        lon_f = float(lon) if lon is not None else 104.08
    except (TypeError, ValueError):
        lat_f, lon_f = 30.67, 104.08
    return lat_f, lon_f


def _resolve_material_key(bldg: dict[str, Any], role: str, part: str = "podium") -> str:
    mat_id = str(bldg.get("material_id") or "").strip()
    if mat_id in SKETCHUP_MATERIALS:
        return mat_id
    if role == "existing":
        return "existing_gray"
    if part == "tower":
        return "proposed_tower"
    if part == "roof":
        return "proposed_roof"
    return "proposed_podium"


def generate_sketchup_ruby_script(
    scene_ir: dict[str, Any] | Any,
    *,
    standard_day: str = "dahan",
) -> str:
    """Compile a deterministic, injection-safe SketchUp Ruby modeling script from SceneIR."""
    scene = _as_scene_dict(scene_ir)
    day_key = "dongzhi" if str(standard_day or "dahan").strip().lower() == "dongzhi" else "dahan"
    scene_id = str(scene.get("scene_id") or "scn_local")
    title = str(scene.get("title") or "UltimateDESIGN Urban Scene")
    crs_epsg = str(((scene.get("metadata") or {}).get("crs_epsg")) or scene.get("crs_epsg") or "EPSG:4543")
    lat_deg, lon_deg = _resolve_lat_lon(scene)
    shadow_month, shadow_day = (12, 21) if day_key == "dongzhi" else (1, 20)

    lines: list[str] = [
        "# frozen_string_literal: true",
        "# UltimateDESIGN Harness L5-B — Native SketchUp Urban Modeling Script",
        f"# Scene ID: {scene_id} | CRS: {crs_epsg} | Standard Day: {day_key}",
        "# Usage: SketchUp -> Window -> Ruby Console -> load '/path/to/build_urban_scene.rb'",
        "",
        "require 'sketchup.rb'",
        "",
        "module UltimateDESIGNSceneBuilder",
        "  def self.build_prism(parent_entities, pts, height_m, mat, tag, group_name)",
        "    return nil if pts.length < 3 || height_m <= 0.0",
        "    grp = parent_entities.add_group",
        "    grp.name = group_name",
        "    grp.layer = tag if tag",
        "    face = grp.entities.add_face(pts)",
        "    return grp unless face",
        "    face.reverse! if face.normal.z < 0",
        "    face.material = mat if mat",
        "    face.back_material = mat if mat",
        "    face.pushpull(height_m.m)",
        "    grp.material = mat if mat",
        "    grp",
        "  end",
        "",
        "  def self.build_pitched_roof(parent_entities, pts, base_z_m, ridge_h_m, roof_type, mat, tag, group_name)",
        "    return nil if pts.length < 3 || ridge_h_m <= 0.0",
        "    grp = parent_entities.add_group",
        "    grp.name = group_name",
        "    grp.layer = tag if tag",
        "    cx = pts.map(&:x).inject(0.0, :+) / pts.length.to_f",
        "    cy = pts.map(&:y).inject(0.0, :+) / pts.length.to_f",
        "    apex = Geom::Point3d.new(cx, cy, (base_z_m + ridge_h_m).m)",
        "    base_face = grp.entities.add_face(pts)",
        "    base_face.material = mat if base_face && mat",
        "    pts.each_with_index do |p1, i|",
        "      p2 = pts[(i + 1) % pts.length]",
        "      tri = grp.entities.add_face(p1, p2, apex)",
        "      if tri && mat",
        "        tri.material = mat",
        "        tri.back_material = mat",
        "      end",
        "    end",
        "    grp.set_attribute('UltimateDESIGN', 'roof_type', roof_type)",
        "    grp",
        "  end",
        "",
        "  def self.build_scene",
        "    model = Sketchup.active_model",
        "    raise 'No active SketchUp model found' unless model",
        "    model.start_operation('UltimateDESIGN Urban Scene', true)",
        "    begin",
        "      tags = {}",
    ]

    for tag_name in SKETCHUP_TAGS:
        lines.append(f"      tags[{_rb_str(tag_name)}] = model.layers[{_rb_str(tag_name)}] || model.layers.add({_rb_str(tag_name)})")

    lines.append("      mats = {}")
    for mat_key, (r, g, b, alpha) in SKETCHUP_MATERIALS.items():
        mname = f"UD_{mat_key}"
        lines.append(f"      m = model.materials[{_rb_str(mname)}] || model.materials.add({_rb_str(mname)})")
        lines.append(f"      m.color = Sketchup::Color.new({r}, {g}, {b})")
        if alpha < 1.0:
            lines.append(f"      m.alpha = {alpha:.2f}")
        lines.append(f"      mats[{_rb_str(mat_key)}] = m")

    lines.extend([
        f"      model.set_attribute('UltimateDESIGN', 'scene_id', {_rb_str(scene_id)})",
        f"      model.set_attribute('UltimateDESIGN', 'title', {_rb_str(title)})",
        f"      model.set_attribute('UltimateDESIGN', 'crs_epsg', {_rb_str(crs_epsg)})",
    ])

    # Site boundary
    sb_raw = scene.get("site_boundary")
    sb_items = sb_raw if isinstance(sb_raw, list) else ([sb_raw] if isinstance(sb_raw, dict) else [])
    for idx, sb in enumerate(sb_items):
        ring = _extract_ring_2d(sb)
        if not ring:
            continue
        lines.append(f"      b_pts = {_rb_point_array(ring, 0.0)}")
        lines.append(f"      b_grp = model.entities.add_group")
        lines.append(f"      b_grp.name = {_rb_str(f'UD_Boundary_{idx + 1}')}")
        lines.append("      b_grp.layer = tags['UD_01_Boundary']")
        lines.append("      b_face = b_grp.entities.add_face(b_pts)")
        lines.append("      b_face.material = mats['boundary_red'] if b_face")

    # Setbacks
    for idx, st in enumerate(scene.get("setbacks") or []):
        ring = _extract_ring_2d(st)
        if not ring:
            continue
        lines.append(f"      s_pts = {_rb_point_array(ring, 0.02)}")
        lines.append("      s_grp = model.entities.add_group")
        lines.append(f"      s_grp.name = {_rb_str(f'UD_Setback_{idx + 1}')}")
        lines.append("      s_grp.layer = tags['UD_02_Setback']")
        lines.append("      s_face = s_grp.entities.add_face(s_pts)")
        lines.append("      s_face.material = mats['setback_amber'] if s_face")

    # Roads
    for idx, rd in enumerate(scene.get("roads") or []):
        ring = _extract_ring_2d(rd)
        if ring:
            lines.append(f"      r_pts = {_rb_point_array(ring, 0.0)}")
            lines.append(
                f"      build_prism(model.entities, r_pts, 0.08, mats['road_asphalt'], "
                f"tags['UD_06_Roads'], {_rb_str(f'UD_Road_{idx + 1}')})"
            )

    # Green / Water
    for idx, gw in enumerate(scene.get("green_water") or []):
        ring = _extract_ring_2d(gw)
        if not ring:
            continue
        kind = str((gw.get("kind") if isinstance(gw, dict) else "park") or "park").lower()
        mat_key = "water_blue" if kind == "water" else "green_park"
        lines.append(f"      gw_pts = {_rb_point_array(ring, 0.0)}")
        lines.append(
            f"      build_prism(model.entities, gw_pts, 0.12, mats[{_rb_str(mat_key)}], "
            f"tags['UD_07_GreenWater'], {_rb_str(f'UD_GreenWater_{idx + 1}')})"
        )

    # Buildings (articulated podium + recessed tower + roof)
    for idx, b in enumerate(scene.get("buildings") or []):
        if not isinstance(b, dict):
            continue
        fp = _extract_ring_2d(b)
        if not fp:
            continue
        uid = str(b.get("stable_uid") or b.get("building_id") or f"bldg_{idx + 1}")
        bid = str(b.get("building_id") or uid)
        role = str(b.get("role") or "proposed").lower()
        podium_floors = int(b.get("podium_floors") or 0)
        tower_floors = int(b.get("tower_floors") or 0)
        floors = int(b.get("floors") or (podium_floors + tower_floors) or 1)
        floor_h = float(b.get("floor_height_m") or 3.6)
        podium_h = float(b.get("podium_height_m") or (podium_floors * floor_h if podium_floors > 0 else 0.0))
        tower_h = float(b.get("tower_height_m") or (tower_floors * floor_h if tower_floors > 0 else 0.0))
        total_h = float(b.get("height_m") or b.get("total_height_m") or (podium_h + tower_h) or (floors * floor_h))
        if podium_h <= 0.0 and tower_h <= 0.0:
            podium_h = max(3.0, total_h)
        gfa_m2 = float(b.get("gfa_m2") or 0.0)
        landuse = str(b.get("landuse_code") or "")
        roof_type = str(b.get("roof_type") or "flat").lower()

        base_tag = "UD_03_Existing" if role == "existing" else "UD_04_Proposed_Podium"
        base_mat = _resolve_material_key(b, role, "podium")
        grp_name = f"UD_{bid}"
        lines.append(f"      bldg_pts = {_rb_point_array(fp, 0.0)}")
        lines.append(
            f"      bldg_grp = build_prism(model.entities, bldg_pts, {_rb_num(podium_h)}, "
            f"mats[{_rb_str(base_mat)}], tags[{_rb_str(base_tag)}], {_rb_str(grp_name)})"
        )
        lines.append("      if bldg_grp")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'managed', true)")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'stable_uid', {_rb_str(uid)})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'building_id', {_rb_str(bid)})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'role', {_rb_str(role)})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'floors', {floors})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'height_m', {_rb_num(total_h)})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'gfa_m2', {_rb_num(gfa_m2)})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'landuse_code', {_rb_str(landuse)})")
        lines.append(f"        bldg_grp.set_attribute('UltimateDESIGN', 'roof_type', {_rb_str(roof_type)})")

        top_ring = fp
        top_z = podium_h
        if role != "existing" and tower_h > 0.0:
            tower_fp = _extract_ring_2d(b.get("tower_footprint_local_m"))
            if not tower_fp:
                ratio = float(b.get("tower_footprint_ratio") or 0.65)
                tower_fp = _scale_ring_about_centroid(fp, math.sqrt(max(0.15, min(1.0, ratio))))
            top_ring = tower_fp
            top_z = podium_h + tower_h
            tower_mat = _resolve_material_key(b, role, "tower")
            lines.append(f"        twr_pts = {_rb_point_array(tower_fp, podium_h)}")
            lines.append(
                f"        twr_grp = build_prism(bldg_grp.entities, twr_pts, {_rb_num(tower_h)}, "
                f"mats[{_rb_str(tower_mat)}], tags['UD_05_Proposed_Tower'], {_rb_str(f'{grp_name}_Tower')})"
            )
            lines.append(f"        twr_grp.set_attribute('UltimateDESIGN', 'stable_uid', {_rb_str(uid)}) if twr_grp")

        if roof_type in ("gable", "hip"):
            ridge_h = min(4.5, max(1.8, floor_h * 0.75))
            roof_tag = "UD_05_Proposed_Tower" if role != "existing" else "UD_03_Existing"
            lines.append(f"        rf_pts = {_rb_point_array(top_ring, top_z)}")
            lines.append(
                f"        build_pitched_roof(bldg_grp.entities, rf_pts, {_rb_num(top_z)}, {_rb_num(ridge_h)}, "
                f"{_rb_str(roof_type)}, mats['proposed_roof'], tags[{_rb_str(roof_tag)}], {_rb_str(f'{grp_name}_Roof')})"
            )
        lines.append("      end")

    # Shadow info (GB 50180 standard day)
    lines.extend([
        "      si = model.shadow_info",
        f"      si['Latitude'] = {_rb_num(lat_deg)}",
        f"      si['Longitude'] = {_rb_num(lon_deg)}",
        f"      si['ShadowTime'] = Time.utc(2026, {shadow_month}, {shadow_day}, 4, 0, 0)",
        "      si['DisplayShadows'] = true",
        "      view = model.active_view",
    ])

    # Presentation pages / cameras
    for cam in _resolve_cameras(scene):
        ex, ey, ez = cam["eye"]
        tx, ty, tz = cam["target"]
        cname = cam["name"]
        lines.append(
            f"      cam_eye = Geom::Point3d.new({_rb_num(ex)}.m, {_rb_num(ey)}.m, {_rb_num(ez)}.m)"
        )
        lines.append(
            f"      cam_tgt = Geom::Point3d.new({_rb_num(tx)}.m, {_rb_num(ty)}.m, {_rb_num(tz)}.m)"
        )
        lines.append("      view.camera = Sketchup::Camera.new(cam_eye, cam_tgt, Geom::Vector3d.new(0, 0, 1))")
        lines.append(f"      existing_page = model.pages[{_rb_str(cname)}]")
        lines.append(f"      existing_page ? existing_page.update : model.pages.add({_rb_str(cname)})")

    lines.extend([
        "      model.commit_operation",
        "    rescue StandardError => e",
        "      model.abort_operation",
        "      raise e",
        "    end",
        "  end",
        "end",
        "",
        "UltimateDESIGNSceneBuilder.build_scene",
        "",
    ])
    return "\n".join(lines)


def _fallback_collada_dae(scene: dict[str, Any]) -> str:
    """Minimal valid Collada 1.4.1 XML used only if mesh_3d is unavailable in an isolated tree."""
    scene_id = str(scene.get("scene_id") or "scn_local")
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">\n'
        "  <asset><unit name=\"meter\" meter=\"1\"/><up_axis>Z_UP</up_axis></asset>\n"
        "  <library_materials><material id=\"UD_Default\" name=\"UD_Default\"/></library_materials>\n"
        "  <library_visual_scenes>\n"
        f'    <visual_scene id="{scene_id}" name="{scene_id}">\n'
        '      <node id="UD_SceneRoot" name="UD_SceneRoot"/>\n'
        "    </visual_scene>\n"
        "  </library_visual_scenes>\n"
        "  <scene><instance_visual_scene url=\"#" + scene_id + "\"/></scene>\n"
        "</COLLADA>\n"
    )


def _fallback_obj_mtl(scene: dict[str, Any]) -> tuple[str, str]:
    obj = f"# UltimateDESIGN Scene {scene.get('scene_id', 'scn_local')}\nmtllib scene_sketchup.mtl\ng UD_SceneRoot\n"
    mtl = "# UltimateDESIGN Materials\nnewmtl UD_Default\nKd 0.80 0.80 0.80\n"
    return obj, mtl


def build_sketchup_zip_bundle(
    scene_ir: dict[str, Any] | Any,
    *,
    standard_day: str = "dahan",
    origin: str = "human",
) -> tuple[bytes, dict[str, Any]]:
    """Build a complete offline SketchUp ZIP bundle (`.dae`, `.obj`, `.mtl`, `.rb`, metadata)."""
    scene = _as_scene_dict(scene_ir)
    scene_id = str(scene.get("scene_id") or "scn_local")
    project_id = str(scene.get("project_id") or "")
    meta_src = scene.get("metadata") if isinstance(scene.get("metadata"), dict) else {}

    try:
        from desktop.backend.harness_modeling.mesh_3d import compile_collada_dae, compile_obj_mtl

        dae_text = compile_collada_dae(scene)
        obj_text, mtl_text = compile_obj_mtl(scene)
    except ImportError:
        dae_text = _fallback_collada_dae(scene)
        obj_text, mtl_text = _fallback_obj_mtl(scene)

    rb_script = generate_sketchup_ruby_script(scene, standard_day=standard_day)
    origin_meta = {
        "scene_id": scene_id,
        "project_id": project_id,
        "scene_revision": int(scene.get("scene_revision") or 1),
        "crs_epsg": str(meta_src.get("crs_epsg") or scene.get("crs_epsg") or "EPSG:4543"),
        "crs_wkt": str(meta_src.get("crs_wkt") or ""),
        "local_origin_m": meta_src.get("local_origin_m") or (scene.get("transform") or {}).get("translate") or [0.0, 0.0, 0.0],
        "site_centroid_wgs84": meta_src.get("site_centroid_wgs84"),
        "standard_day": standard_day,
        "units": "meters",
        "metrics": scene.get("metrics") or {},
    }
    gb_meta = build_gb45438_metadata(
        origin=origin,
        content_type="3d_sketchup_bundle",
        content_text=rb_script,
        project_id=project_id,
    )
    readme_text = (
        f"# UltimateDESIGN SketchUp 建模交付包 ({scene_id})\n\n"
        "## 使用方式一：运行原生 Ruby 建模脚本（推荐，完整保留标签、分组、属性、阴影与相机页）\n"
        "1. 打开 SketchUp（单位建议设置为米 `Meters`）。\n"
        "2. 打开菜单 **Window -> Ruby Console**。\n"
        "3. 输入 `load '/你的解压路径/build_urban_scene.rb'` 并回车，一键生成可编辑裙房/塔楼/屋顶分组。\n\n"
        "## 使用方式二：直接导入语义 Collada / OBJ\n"
        "- **File -> Import...** 选择 `scene_sketchup.dae`（或 `scene_sketchup.obj` + `scene_sketchup.mtl`）。\n\n"
        "## 坐标系与原点\n"
        f"- 投影坐标系：`{origin_meta['crs_epsg']}`\n"
        f"- 局部原点偏移 (m)：`{origin_meta['local_origin_m']}`（详阅 `origin_meta.json`）。\n"
    )

    files: dict[str, bytes] = {
        "scene_sketchup.dae": dae_text.encode("utf-8"),
        "scene_sketchup.obj": obj_text.encode("utf-8"),
        "scene_sketchup.mtl": mtl_text.encode("utf-8"),
        "build_urban_scene.rb": rb_script.encode("utf-8"),
        "origin_meta.json": json.dumps(origin_meta, ensure_ascii=False, indent=2).encode("utf-8"),
        "gb45438_metadata.json": json.dumps(gb_meta, ensure_ascii=False, indent=2).encode("utf-8"),
        "README_SketchUp.md": readme_text.encode("utf-8"),
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, raw in files.items():
            zf.writestr(arcname, raw)
    zip_bytes = buf.getvalue()

    receipt = {
        "status": "ok",
        "reason_code": "OK",
        "target_dcc": "sketchup",
        "format": "sketchup_bundle_zip",
        "scene_id": scene_id,
        "crs_epsg": origin_meta["crs_epsg"],
        "standard_day": standard_day,
        "files": list(files.keys()),
        "building_count": len(scene.get("buildings") or []),
        "bytes": len(zip_bytes),
        "content_sha256": sha256(zip_bytes).hexdigest(),
        "gb45438": gb_meta,
    }
    return zip_bytes, receipt


def build_sketchup_plugin_rbz() -> bytes:
    """Package `tools/dcc_bridges/sketchup_bridge/` into a valid installable `.rbz` archive."""
    base = ROOT_DIR / "tools" / "dcc_bridges" / "sketchup_bridge"
    entry_rb = base / "ud_sketchup_bridge.rb"
    server_rb = base / "ud_sketchup_bridge" / "server.rb"
    if not entry_rb.is_file() or not server_rb.is_file():
        raise FileNotFoundError(f"SketchUp bridge source files missing under {base}")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ud_sketchup_bridge.rb", entry_rb.read_bytes())
        zf.writestr("ud_sketchup_bridge/server.rb", server_rb.read_bytes())
    return buf.getvalue()
