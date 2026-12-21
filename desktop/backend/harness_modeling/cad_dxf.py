"""Bidirectional AutoCAD DXF Engine (`ezdxf`) — Import/Audit + 2D GB/T & 3D 3DFACE Export.

Strict Invariants:
- Lazy-imports `ezdxf` inside functions so backend startup stays fast.
- Detects binary AutoCAD `.dwg` (`AC10xx` binary magic) without crashing and returns actionable
  `status="blocked", reason_code="UNSUPPORTED_BINARY_DWG"` guidance.
- 2D DXF exports AutoCAD R2010 (`AC1024`) UTF-8 with 10 national GB/T layers (`01_BOUNDARY`..`10_TITLEBLOCK_A3`),
  `$INSUNITS=6`, TrueColor + ACI, `HATCH`, metric `DIMENSION`, 经济技术指标总表, A3 titleblock,
  north arrow, and scale bar, verified by `ezdxf.read()` roundtrip.
- 3D DXF exports true 3D `3DFACE` solid shells per building role (`03_EXISTING_BLDG_3D`, `04_PROPOSED_PODIUM_3D`,
  `05_PROPOSED_TOWER_3D`, `05_PROPOSED_ROOF_3D`), verified by `ezdxf.read()` roundtrip.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
from typing import Any
import zipfile

from pyproj import CRS, Transformer
from shapely import affinity
from shapely.geometry import LineString, Polygon, mapping
from shapely.ops import transform as shapely_transform

from desktop.backend.harness_modeling.mesh_3d import _compile_scene_parts
from desktop.backend.harness_modeling.scene_ir import (
    UrbanDesignSceneIR,
    _ring_to_polygon,
    normalize_scene_ir,
)
from desktop.backend.harness_s6.compliance import (
    GB45438_EXPLICIT_SHORT,
    GB45438_HUMAN_SHORT,
    GB45438_STANDARD,
    OSM_ODBL_NOTICE,
    build_gb45438_metadata,
)

# 10 National GB/T Urban Planning 2D CAD Layers
CAD_2D_LAYERS: dict[str, dict[str, Any]] = {
    "01_BOUNDARY": {"label": "规划红线", "aci": 1, "rgb": (255, 0, 0), "linetype": "Continuous"},
    "02_SETBACK": {"label": "建筑退线", "aci": 6, "rgb": (220, 38, 127), "linetype": "DASHED"},
    "03_EXISTING_BLDG": {"label": "现状保留建筑", "aci": 8, "rgb": (160, 168, 176), "linetype": "Continuous"},
    "04_PROPOSED_PODIUM": {"label": "拟建裙房", "aci": 30, "rgb": (235, 140, 40), "linetype": "Continuous"},
    "05_PROPOSED_TOWER": {"label": "拟建塔楼", "aci": 2, "rgb": (255, 205, 0), "linetype": "Continuous"},
    "06_ROAD_CENTER": {"label": "道路中心线与路幅", "aci": 5, "rgb": (30, 144, 255), "linetype": "CENTER"},
    "07_GREEN_WATER": {"label": "绿地与水体", "aci": 3, "rgb": (34, 139, 34), "linetype": "Continuous"},
    "08_DIMENSIONS": {"label": "尺寸与退线标注", "aci": 7, "rgb": (45, 55, 72), "linetype": "Continuous"},
    "09_ANNOTATIONS": {"label": "指标总表与文字标注", "aci": 7, "rgb": (30, 41, 59), "linetype": "Continuous"},
    "10_TITLEBLOCK_A3": {"label": "A3国标图框/指北针/比例尺", "aci": 7, "rgb": (15, 23, 42), "linetype": "Continuous"},
}

CAD_3D_LAYERS: dict[str, dict[str, Any]] = {
    "01_BOUNDARY_3D": {"label": "三维红线", "aci": 1, "rgb": (255, 0, 0)},
    "03_EXISTING_BLDG_3D": {"label": "现状建筑三维体块", "aci": 8, "rgb": (175, 182, 190)},
    "04_PROPOSED_PODIUM_3D": {"label": "拟建裙房三维体块", "aci": 30, "rgb": (232, 168, 92)},
    "05_PROPOSED_TOWER_3D": {"label": "拟建塔楼三维体块", "aci": 2, "rgb": (148, 191, 224)},
    "05_PROPOSED_ROOF_3D": {"label": "拟建屋面三维构件", "aci": 9, "rgb": (92, 102, 115)},
    "06_ROAD_3D": {"label": "道路三维面层", "aci": 5, "rgb": (97, 105, 117)},
    "07_GREEN_WATER_3D": {"label": "绿地水体三维面层", "aci": 3, "rgb": (117, 173, 112)},
}

_INSUNITS_LABELS: dict[int, str] = {
    0: "Unitless",
    1: "Inches",
    2: "Feet",
    3: "Miles",
    4: "Millimeters",
    5: "Centimeters",
    6: "Meters",
    7: "Kilometers",
}


def _load_ezdxf():
    import ezdxf

    return ezdxf


def _is_binary_dwg(raw: bytes, filename: str = "") -> tuple[bool, str]:
    """Detect AutoCAD binary DWG (`AC10xx` binary magic header)."""
    if len(raw) >= 6 and raw[:4] == b"AC10":
        magic = raw[:6].decode("ascii", errors="ignore")
        # Binary DWG has NUL or control bytes right after the 6-char AC10xx signature
        sample = raw[6:64]
        if any(b == 0 or (b < 9) or (14 <= b < 32) for b in sample) or b"SECTION" not in raw[:512]:
            return True, magic
    if str(filename or "").strip().lower().endswith(".dwg"):
        if b"SECTION" not in raw[:512]:
            magic = raw[:6].decode("ascii", errors="ignore")
            return True, magic or "DWG"
    return False, ""


def _decode_dxf_bytes(raw: bytes) -> tuple[str, str]:
    """Decode ASCII/UTF-8/GBK DXF payload safely."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "gbk", "cp936", "latin-1"):
        try:
            return raw.decode(enc, errors="strict"), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _extract_polyline_pts(entity: Any) -> tuple[list[tuple[float, float]], bool] | None:
    etype = entity.dxftype()
    if etype == "LWPOLYLINE":
        pts = [(float(p[0]), float(p[1])) for p in entity.get_points("xy")]
        is_closed = bool(getattr(entity, "closed", False) or getattr(entity, "is_closed", False))
        return pts, is_closed
    if etype == "POLYLINE":
        try:
            pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in entity.vertices]
            is_closed = bool(entity.is_closed)
            return pts, is_closed
        except Exception:
            return None
    return None


def _classify_dxf_layer_role(layer_name: str) -> str:
    low = str(layer_name or "").strip().lower()
    if any(k in low for k in ("bound", "redline", "红线", "用地边界")):
        return "boundary"
    if any(k in low for k in ("exist", "保留", "现状")):
        return "existing_building"
    if any(k in low for k in ("podium", "tower", "bldg", "build", "mass", "建筑", "拟建")):
        return "proposed_building"
    if any(k in low for k in ("road", "street", "道路", "路网")):
        return "road"
    if any(k in low for k in ("green", "park", "water", "绿地", "水体", "广场")):
        return "green_water"
    return "parcel"


def import_and_audit_dxf(
    dxf_bytes: bytes,
    *,
    filename: str = "upload.dxf",
    source_crs: str | None = None,
    target_crs: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Audit an uploaded AutoCAD DXF (rejecting binary DWG cleanly) and emit structured QA + GeoJSON preview."""
    raw = bytes(dxf_bytes or b"")
    if not raw:
        return {
            "status": "blocked",
            "reason_code": "EMPTY_DXF_FILE",
            "filename": filename,
            "guidance": "上传的 DXF 文件为空，请上传有效 AutoCAD DXF 图纸。",
            "layers": [],
            "entity_types": {},
            "entity_counts": {},
            "total_entities": 0,
            "bbox": None,
            "unit_warning": None,
            "warnings": [{"severity": "error", "code": "EMPTY_DXF_FILE", "message": "文件内容为空。"}],
            "issues": [{"severity": "error", "code": "EMPTY_DXF_FILE", "message": "文件内容为空。"}],
            "total_parcel_area_m2": 0.0,
            "polyline_audit": {
                "closed_count": 0,
                "open_count": 0,
                "self_intersection_count": 0,
                "sliver_count": 0,
                "total_parcel_area_m2": 0.0,
                "parcels": [],
                "open_polylines": [],
            },
            "closure_audit": {
                "closed_count": 0,
                "open_count": 0,
                "self_intersection_count": 0,
                "sliver_count": 0,
            },
            "preview_geojson": {"type": "FeatureCollection", "features": []},
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "scene_ir_seed": None,
        }

    is_dwg, magic = _is_binary_dwg(raw, filename=filename)
    if is_dwg:
        msg = (
            f"检测到二进制 AutoCAD DWG 文件（标识 {magic or 'AC10xx'}）。"
            "请先在 AutoCAD 中执行「另存为 -> AutoCAD 2010/2018 DXF (*.dxf)」"
            "或使用 ODA File Converter 转为 UTF-8 DXF 后重新导入。"
        )
        return {
            "status": "blocked",
            "reason_code": "UNSUPPORTED_BINARY_DWG",
            "filename": filename,
            "dwg_magic": magic,
            "guidance": msg,
            "layers": [],
            "entity_types": {},
            "entity_counts": {},
            "total_entities": 0,
            "bbox": None,
            "unit_warning": None,
            "warnings": [{"severity": "error", "code": "UNSUPPORTED_BINARY_DWG", "message": msg}],
            "issues": [{"severity": "error", "code": "UNSUPPORTED_BINARY_DWG", "message": msg}],
            "total_parcel_area_m2": 0.0,
            "polyline_audit": {
                "closed_count": 0,
                "open_count": 0,
                "self_intersection_count": 0,
                "sliver_count": 0,
                "total_parcel_area_m2": 0.0,
                "parcels": [],
                "open_polylines": [],
            },
            "closure_audit": {
                "closed_count": 0,
                "open_count": 0,
                "self_intersection_count": 0,
                "sliver_count": 0,
            },
            "preview_geojson": {"type": "FeatureCollection", "features": []},
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "scene_ir_seed": None,
        }

    ezdxf = _load_ezdxf()
    text, decoded_as = _decode_dxf_bytes(raw)
    try:
        doc = ezdxf.read(StringIO(text))
    except Exception as exc:
        msg = f"DXF 解析失败：{type(exc).__name__}。请确认文件为标准 ASCII/UTF-8/GBK AutoCAD DXF。"
        return {
            "status": "blocked",
            "reason_code": "INVALID_DXF_SYNTAX",
            "filename": filename,
            "guidance": msg,
            "layers": [],
            "entity_types": {},
            "entity_counts": {},
            "total_entities": 0,
            "bbox": None,
            "unit_warning": None,
            "warnings": [{"severity": "error", "code": "INVALID_DXF_SYNTAX", "message": msg}],
            "issues": [{"severity": "error", "code": "INVALID_DXF_SYNTAX", "message": msg}],
            "total_parcel_area_m2": 0.0,
            "polyline_audit": {
                "closed_count": 0,
                "open_count": 0,
                "self_intersection_count": 0,
                "sliver_count": 0,
                "total_parcel_area_m2": 0.0,
                "parcels": [],
                "open_polylines": [],
            },
            "closure_audit": {
                "closed_count": 0,
                "open_count": 0,
                "self_intersection_count": 0,
                "sliver_count": 0,
            },
            "preview_geojson": {"type": "FeatureCollection", "features": []},
            "overlay_geojson": {"type": "FeatureCollection", "features": []},
            "scene_ir_seed": None,
        }

    msp = doc.modelspace()
    dxf_version = str(doc.dxfversion or "")
    codepage = str(doc.header.get("$DWGCODEPAGE", "") or "")
    insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    insunits_label = _INSUNITS_LABELS.get(insunits, f"Code({insunits})")

    layer_counts: dict[str, int] = {}
    layer_colors: dict[str, int] = {}
    for lyr in doc.layers:
        lname = str(lyr.dxf.name)
        layer_counts.setdefault(lname, 0)
        layer_colors[lname] = int(getattr(lyr.dxf, "color", 7))

    entity_types: dict[str, int] = {}
    all_xs: list[float] = []
    all_ys: list[float] = []
    raw_polylines: list[tuple[str, list[tuple[float, float]], bool]] = []
    raw_lines: list[tuple[str, list[tuple[float, float]]]] = []

    total_entities = 0
    for ent in msp:
        total_entities += 1
        et = str(ent.dxftype())
        entity_types[et] = entity_types.get(et, 0) + 1
        lname = str(getattr(ent.dxf, "layer", "0") or "0")
        layer_counts[lname] = layer_counts.get(lname, 0) + 1

        if et in ("LWPOLYLINE", "POLYLINE"):
            extracted = _extract_polyline_pts(ent)
            if extracted is not None:
                pts, closed = extracted
                for x, y in pts:
                    if math.isfinite(x) and math.isfinite(y):
                        all_xs.append(x)
                        all_ys.append(y)
                raw_polylines.append((lname, pts, closed))
        elif et == "LINE":
            try:
                p0 = (float(ent.dxf.start.x), float(ent.dxf.start.y))
                p1 = (float(ent.dxf.end.x), float(ent.dxf.end.y))
                all_xs.extend([p0[0], p1[0]])
                all_ys.extend([p0[1], p1[1]])
                raw_lines.append((lname, [p0, p1]))
            except Exception:
                pass
        elif et == "3DFACE":
            for attr in ("vtx0", "vtx1", "vtx2", "vtx3"):
                v = getattr(ent.dxf, attr, None)
                if v is not None:
                    all_xs.append(float(v.x))
                    all_ys.append(float(v.y))

    warnings: list[dict[str, Any]] = []
    bbox: list[float] | None = None
    coord_diag = "empty"
    unit_scale_hint = 1.0

    if all_xs and all_ys:
        minx, maxx = min(all_xs), max(all_xs)
        miny, maxy = min(all_ys), max(all_ys)
        bbox = [round(minx, 4), round(miny, 4), round(maxx, 4), round(maxy, 4)]
        span_x = maxx - minx
        span_y = maxy - miny
        max_span = max(span_x, span_y)

        if insunits == 4 or (max_span > 25_000.0 and not (-180.0 <= minx <= maxx <= 180.0 and -90.0 <= miny <= maxy <= 90.0)):
            coord_diag = "millimeters_suspected"
            unit_scale_hint = 0.001
            warnings.append({
                "severity": "warning",
                "code": "MILLIMETER_UNITS_SUSPECTED",
                "message": (
                    f"检测到图纸单位 $INSUNITS={insunits} ({insunits_label}) 或图幅跨度 {max_span:.1f}，"
                    "疑似以毫米 (mm) 绘图；导入三维模型前建议按 0.001 缩放为米制 (m)。"
                ),
            })
        elif -180.0 <= minx <= maxx <= 180.0 and -90.0 <= miny <= maxy <= 90.0 and max_span < 2.0:
            coord_diag = "degrees_wgs84_suspected"
            unit_scale_hint = 1.0
            warnings.append({
                "severity": "warning",
                "code": "DEGREES_COORDINATES_SUSPECTED",
                "message": "检测到图纸坐标位于经纬度区间，建议转换为 CGCS2000 投影米制后再进行面积/退线精确量算。",
            })
        elif abs(minx) > 100_000.0 or abs(miny) > 100_000.0:
            coord_diag = "meters_projected"
            unit_scale_hint = 1.0
        else:
            coord_diag = "meters_local"
            unit_scale_hint = 1.0
            if insunits == 0:
                warnings.append({
                    "severity": "info",
                    "code": "INSUNITS_UNSPECIFIED",
                    "message": "图纸未声明 $INSUNITS（默认 Unitless），已按本地米制 (1:1 m) 校核。",
                })

    # Optional CRS transform for overlay_geojson
    crs_for_overlay = source_crs or (target_crs if coord_diag == "meters_projected" else None)
    to_wgs = None
    if crs_for_overlay and coord_diag in ("meters_projected", "meters_local"):
        try:
            to_wgs = Transformer.from_crs(crs_for_overlay, "EPSG:4326", always_xy=True).transform
        except Exception:
            to_wgs = None

    closed_count = 0
    open_count = 0
    self_intersection_count = 0
    sliver_count = 0
    total_parcel_area_m2 = 0.0
    parcels_audit: list[dict[str, Any]] = []
    open_polylines_audit: list[dict[str, Any]] = []
    preview_features: list[dict[str, Any]] = []
    overlay_features: list[dict[str, Any]] = []
    seed_parcels: list[dict[str, Any]] = []
    seed_buildings: list[dict[str, Any]] = []
    seed_roads: list[dict[str, Any]] = []
    seed_green: list[dict[str, Any]] = []

    area_scale = unit_scale_hint * unit_scale_hint

    for idx, (lname, pts, closed_flag) in enumerate(raw_polylines):
        if len(pts) < 2:
            continue
        gap = math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
        effectively_closed = (closed_flag and len(pts) >= 3) or (len(pts) >= 4 and gap <= 1e-3 / max(unit_scale_hint, 1e-6))
        role = _classify_dxf_layer_role(lname)

        if effectively_closed:
            closed_count += 1
            ring = list(pts)
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            poly = Polygon(ring)
            is_valid = bool(poly.is_valid)
            if not is_valid:
                self_intersection_count += 1
                warnings.append({
                    "severity": "warning",
                    "code": "SELF_INTERSECTING_POLYLINE",
                    "message": f"图层 {lname} 第 {idx + 1} 条闭合多段线存在自相交或拓扑异常，已尝试自动修复。",
                })
                fixed = poly.buffer(0)
                if isinstance(fixed, Polygon) and not fixed.is_empty:
                    poly = fixed
            area_raw = float(poly.area)
            perim_raw = float(poly.length)
            area_m2 = round(area_raw * area_scale, 2)
            perim_m = round(perim_raw * unit_scale_hint, 2)
            compactness = (4.0 * math.pi * area_raw / (perim_raw * perim_raw)) if perim_raw > 1e-6 else 0.0
            is_sliver = bool(area_m2 < 1.0 or (area_m2 < 50.0 and compactness < 0.03))
            if is_sliver:
                sliver_count += 1
                warnings.append({
                    "severity": "warning",
                    "code": "SLIVER_POLYGON_DETECTED",
                    "message": f"图层 {lname} 第 {idx + 1} 条多段线为狭长碎面（面积 {area_m2} m²），请核查 CAD 叠线。",
                })

            if role in ("parcel", "boundary"):
                total_parcel_area_m2 += area_m2

            rec = {
                "index": idx + 1,
                "layer": lname,
                "role": role,
                "closed": True,
                "area_m2": area_m2,
                "perimeter_m": perim_m,
                "is_valid": is_valid,
                "is_sliver": is_sliver,
                "vertices_count": len(pts),
            }
            parcels_audit.append(rec)
            feat_props = {"layer": "cad_import_parcel", "dxf_layer": lname, "feature_ref": f"cad_poly_{idx + 1}", **rec}
            preview_features.append({"type": "Feature", "geometry": mapping(poly), "properties": feat_props})
            if coord_diag == "degrees_wgs84_suspected":
                overlay_features.append({"type": "Feature", "geometry": mapping(poly), "properties": feat_props})
            elif to_wgs is not None:
                try:
                    wgs_p = shapely_transform(to_wgs, poly)
                    overlay_features.append({"type": "Feature", "geometry": mapping(wgs_p), "properties": feat_props})
                except Exception:
                    pass

            # Populate SceneIR seed in scaled local meters
            scaled_ring = [[round(x * unit_scale_hint, 3), round(y * unit_scale_hint, 3)] for x, y in ring]
            if role in ("existing_building", "proposed_building"):
                seed_buildings.append({
                    "building_id": f"cad_bldg_{len(seed_buildings) + 1}",
                    "role": "existing" if role == "existing_building" else "proposed",
                    "dxf_layer": lname,
                    "footprint_local_m": scaled_ring,
                    "area_m2": area_m2,
                })
            elif role == "green_water":
                seed_green.append({
                    "feature_id": f"cad_gw_{len(seed_green) + 1}",
                    "kind": "park",
                    "dxf_layer": lname,
                    "footprint_local_m": scaled_ring,
                    "area_m2": area_m2,
                })
            else:
                seed_parcels.append({
                    "parcel_id": f"cad_parcel_{len(seed_parcels) + 1}",
                    "dxf_layer": lname,
                    "footprint_local_m": scaled_ring,
                    "area_m2": area_m2,
                })
        else:
            open_count += 1
            ln = LineString(pts)
            gap_m = round(gap * unit_scale_hint, 3)
            len_m = round(float(ln.length) * unit_scale_hint, 2)
            open_rec = {
                "index": idx + 1,
                "layer": lname,
                "role": role,
                "gap_m": gap_m,
                "length_m": len_m,
                "vertices_count": len(pts),
            }
            open_polylines_audit.append(open_rec)
            if role != "road":
                warnings.append({
                    "severity": "warning",
                    "code": "OPEN_POLYLINE",
                    "message": f"图层 {lname} 第 {idx + 1} 条多段线未闭合（首尾缺口 {gap_m} m），无法自动生成地块/建筑面。",
                })
            feat_props = {"layer": "cad_open_polyline_warn", "dxf_layer": lname, "feature_ref": f"cad_open_{idx + 1}", **open_rec}
            preview_features.append({"type": "Feature", "geometry": mapping(ln), "properties": feat_props})
            if coord_diag == "degrees_wgs84_suspected":
                overlay_features.append({"type": "Feature", "geometry": mapping(ln), "properties": feat_props})
            elif to_wgs is not None:
                try:
                    wgs_l = shapely_transform(to_wgs, ln)
                    overlay_features.append({"type": "Feature", "geometry": mapping(wgs_l), "properties": feat_props})
                except Exception:
                    pass
            if role == "road":
                seed_roads.append({
                    "road_id": f"cad_road_{len(seed_roads) + 1}",
                    "dxf_layer": lname,
                    "centerline_local_m": [[round(x * unit_scale_hint, 3), round(y * unit_scale_hint, 3)] for x, y in pts],
                    "length_m": len_m,
                })

    has_warn = any(w["severity"] in ("warning", "error") for w in warnings)
    audit_status = "warning" if has_warn else "ok"
    if total_entities == 0:
        audit_status = "insufficient_data"

    layers_summary = [
        {"name": name, "entity_count": cnt, "color": layer_colors.get(name, 7)}
        for name, cnt in sorted(layer_counts.items())
    ]

    unit_warning_msg = next(
        (w["message"] for w in warnings if w["code"] in ("MILLIMETER_UNITS_SUSPECTED", "DEGREES_COORDINATES_SUSPECTED")),
        None,
    )
    rounded_total_area = round(total_parcel_area_m2, 2)
    polyline_audit = {
        "closed_count": closed_count,
        "open_count": open_count,
        "self_intersection_count": self_intersection_count,
        "sliver_count": sliver_count,
        "total_parcel_area_m2": rounded_total_area,
        "parcels": parcels_audit,
        "open_polylines": open_polylines_audit,
    }
    return {
        "status": audit_status,
        "reason_code": "OK" if audit_status == "ok" else ("EMPTY_MODELSPACE" if total_entities == 0 else "AUDIT_WARNINGS"),
        "filename": filename,
        "project_id": project_id,
        "dxf_version": dxf_version,
        "codepage": codepage,
        "decoded_encoding": decoded_as,
        "insunits": insunits,
        "insunits_label": insunits_label,
        "coordinate_diagnosis": coord_diag,
        "unit_scale_hint": unit_scale_hint,
        "unit_warning": unit_warning_msg,
        "requires_crs_binding": len(overlay_features) == 0 and len(preview_features) > 0,
        "layers": layers_summary,
        "layer_count": len(layers_summary),
        "entity_types": entity_types,
        "entity_counts": entity_types,
        "total_entities": total_entities,
        "bbox": bbox,
        "warnings": warnings,
        "issues": warnings,
        "total_parcel_area_m2": rounded_total_area,
        "polyline_audit": polyline_audit,
        "closure_audit": {
            "closed_count": closed_count,
            "open_count": open_count,
            "self_intersection_count": self_intersection_count,
            "sliver_count": sliver_count,
        },
        "preview_geojson": {"type": "FeatureCollection", "features": preview_features},
        "overlay_geojson": {"type": "FeatureCollection", "features": overlay_features},
        "scene_ir_seed": {
            "parcels": seed_parcels,
            "buildings": seed_buildings,
            "roads": seed_roads,
            "green_water": seed_green,
        },
    }


def _add_layer_to_doc(doc: Any, name: str, spec: dict[str, Any]) -> None:
    if name in doc.layers:
        lyr = doc.layers.get(name)
    else:
        lyr = doc.layers.new(name=name)
    lyr.color = int(spec.get("aci", 7))
    if "rgb" in spec:
        lyr.rgb = tuple(int(c) for c in spec["rgb"])
    lt = str(spec.get("linetype", "Continuous"))
    if lt in doc.linetypes:
        lyr.dxf.linetype = lt


def _sanitize_dxf_text(val: Any) -> str:
    return str(val or "").replace("\r", " ").replace("\n", " ").strip()


def export_cad_2d_dxf(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    include_titleblock: bool = True,
    include_hatch: bool = True,
    include_dims: bool = True,
    use_projected_coords: bool = True,
    verify_roundtrip: bool = True,
) -> tuple[bytes, dict[str, Any]]:
    """Export AutoCAD R2010 (AC1024) UTF-8 2D DXF with 10 GB/T layers, HATCH, DIMENSION, metrics table & A3 titleblock."""
    ezdxf = _load_ezdxf()
    scene = normalize_scene_ir(scene_ir)
    meta = scene.get("metadata") or {}
    origin = (scene.get("transform") or {}).get("translate") or meta.get("local_origin_m") or [0.0, 0.0, 0.0]
    ox = float(origin[0]) if use_projected_coords else 0.0
    oy = float(origin[1]) if use_projected_coords else 0.0

    def _xy(pt: list[float] | tuple[float, float]) -> tuple[float, float]:
        return (round(float(pt[0]) + ox, 3), round(float(pt[1]) + oy, 3))

    def _ring_xy(ring: list[list[float]]) -> list[tuple[float, float]]:
        pts = [_xy(p) for p in ring]
        if len(pts) >= 2 and pts[0] == pts[-1]:
            pts = pts[:-1]
        return pts

    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 6  # Meters
    doc.header["$MEASUREMENT"] = 1  # Metric
    msp = doc.modelspace()

    for lyr_name, spec in CAD_2D_LAYERS.items():
        _add_layer_to_doc(doc, lyr_name, spec)

    def _add_closed_poly(ring: list[list[float]], layer: str, *, hatch_pattern: str | None = None, hatch_scale: float = 1.0, hatch_rgb: tuple[int, int, int] | None = None) -> list[tuple[float, float]]:
        pts = _ring_xy(ring)
        if len(pts) < 3:
            return []
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
        if include_hatch and hatch_pattern:
            try:
                hatch = msp.add_hatch(dxfattribs={"layer": layer})
                if hatch_pattern.upper() == "SOLID":
                    if hatch_rgb is not None:
                        hatch.rgb = hatch_rgb
                    hatch.set_solid_fill()
                else:
                    hatch.set_pattern_fill(hatch_pattern, scale=hatch_scale)
                    if hatch_rgb is not None:
                        hatch.rgb = hatch_rgb
                hatch.paths.add_polyline_path(pts, is_closed=True)
            except Exception:
                pass
        return pts

    # 1. Site boundary & parcels
    sb = scene.get("site_boundary")
    if isinstance(sb, dict) and sb.get("rings_local_m"):
        for r in sb["rings_local_m"]:
            _add_closed_poly(r, "01_BOUNDARY")
    for p in scene.get("parcels") or []:
        pts = _add_closed_poly(p.get("footprint_local_m") or [], "01_BOUNDARY")
        if pts:
            poly = _ring_to_polygon(p.get("footprint_local_m") or [])
            if poly is not None:
                cx, cy = _xy([poly.centroid.x, poly.centroid.y])
                lbl = _sanitize_dxf_text(f"{p.get('name', p.get('parcel_id'))} ({p.get('landuse_code', '')})")
                msp.add_text(lbl, dxfattribs={"layer": "09_ANNOTATIONS", "height": 2.2}).set_placement((cx, cy))

    # 2. Setback zones
    for sbz in scene.get("setbacks") or []:
        _add_closed_poly(sbz.get("footprint_local_m") or [], "02_SETBACK")

    # 3. Roads
    for rd in scene.get("roads") or []:
        cl = rd.get("centerline_local_m") or []
        if len(cl) >= 2:
            msp.add_lwpolyline([_xy(p) for p in cl], close=False, dxfattribs={"layer": "06_ROAD_CENTER"})
        if rd.get("polygon_local_m"):
            _add_closed_poly(rd["polygon_local_m"], "06_ROAD_CENTER")

    # 4. Green & Water
    for gw in scene.get("green_water") or []:
        kind = str(gw.get("kind") or "park")
        rgb = (92, 158, 209) if kind == "water" else (117, 173, 112)
        _add_closed_poly(
            gw.get("footprint_local_m") or [],
            "07_GREEN_WATER",
            hatch_pattern="ANSI31" if kind != "water" else "SOLID",
            hatch_scale=2.0,
            hatch_rgb=rgb,
        )

    # 5. Buildings (existing + proposed podium & tower)
    for b in scene.get("buildings") or []:
        role = b.get("role", "proposed")
        if role == "existing":
            _add_closed_poly(
                b.get("footprint_local_m") or [],
                "03_EXISTING_BLDG",
                hatch_pattern="ANSI31",
                hatch_scale=1.5,
                hatch_rgb=(175, 182, 190),
            )
        else:
            _add_closed_poly(
                b.get("footprint_local_m") or [],
                "04_PROPOSED_PODIUM",
                hatch_pattern="SOLID",
                hatch_rgb=(235, 175, 110),
            )
            if int(b.get("tower_floors") or 0) > 0 and b.get("tower_footprint_local_m"):
                _add_closed_poly(
                    b["tower_footprint_local_m"],
                    "05_PROPOSED_TOWER",
                    hatch_pattern="ANSI37",
                    hatch_scale=1.5,
                    hatch_rgb=(245, 205, 60),
                )
        poly = _ring_to_polygon(b.get("footprint_local_m") or [])
        if poly is not None:
            cx, cy = _xy([poly.centroid.x, poly.centroid.y])
            tag = _sanitize_dxf_text(f"{b['building_id']} {b.get('total_floors', 1)}F / {b.get('total_height_m', 0):.1f}m")
            msp.add_text(tag, dxfattribs={"layer": "09_ANNOTATIONS", "height": 1.6}).set_placement((cx, cy))

    # Extent calculation for dimensions, metrics table, and A3 title block
    ext = meta.get("local_extent_m") or [0.0, 0.0, 0.0, 100.0, 100.0, 20.0]
    min_x = float(ext[0]) + ox
    min_y = float(ext[1]) + oy
    max_x = float(ext[3]) + ox
    max_y = float(ext[4]) + oy
    span_x = max(20.0, max_x - min_x)
    span_y = max(20.0, max_y - min_y)
    dim_offset = max(6.0, min(span_x, span_y) * 0.08)

    # 6. Metric Dimensions
    if include_dims:
        try:
            d_horiz = msp.add_linear_dim(
                base=(min_x, min_y - dim_offset),
                p1=(min_x, min_y),
                p2=(max_x, min_y),
                angle=0,
                dimstyle="EZDXF",
                override={"dimtxt": max(1.5, min(4.0, span_x * 0.018)), "dimasz": max(1.0, min(3.0, span_x * 0.012))},
                dxfattribs={"layer": "08_DIMENSIONS"},
            )
            d_horiz.render()
            d_vert = msp.add_linear_dim(
                base=(min_x - dim_offset, min_y),
                p1=(min_x, min_y),
                p2=(min_x, max_y),
                angle=90,
                dimstyle="EZDXF",
                override={"dimtxt": max(1.5, min(4.0, span_y * 0.018)), "dimasz": max(1.0, min(3.0, span_y * 0.012))},
                dxfattribs={"layer": "08_DIMENSIONS"},
            )
            d_vert.render()
        except Exception:
            pass
        # Explicit setback annotations
        for sbz in scene.get("setbacks") or []:
            poly = _ring_to_polygon(sbz.get("footprint_local_m") or [])
            if poly is not None:
                px, py = _xy([poly.bounds[0], poly.bounds[1]])
                msp.add_text(
                    f"退线 {sbz.get('setback_m', 0):.1f}m",
                    dxfattribs={"layer": "08_DIMENSIONS", "height": 1.5},
                ).set_placement((px, py))

    # 7. Structured 经济技术指标总表 (placed neatly to the right of the site plan)
    metrics = scene.get("metrics") or {}
    tbl_x = max_x + dim_offset * 1.4
    tbl_w = max(55.0, span_x * 0.34)
    row_h = max(4.2, span_y * 0.045)
    txt_h = row_h * 0.44
    origin_lbl = GB45438_EXPLICIT_SHORT if scene.get("origin") in ("ai", "ai_edited") else GB45438_HUMAN_SHORT
    metric_rows = [
        ("经济技术指标总表", f"方案 {scene.get('variant', 'A')} · Rev.{scene.get('scene_revision', 1)}"),
        ("规划用地面积 (m2)", f"{metrics.get('site_area_m2') or metrics.get('parcel_area_m2') or '-'}"),
        ("现状建筑面积 (m2)", f"{metrics.get('existing_gfa_m2', 0.0):.1f}"),
        ("拟建建筑面积 (m2)", f"{metrics.get('proposed_gfa_m2', 0.0):.1f}"),
        ("总计容建筑面积 (m2)", f"{metrics.get('total_gfa_m2', 0.0):.1f}"),
        ("综合容积率 (FAR)", f"{metrics.get('far') if metrics.get('far') is not None else '-'}"),
        ("建筑密度 (BCR %)", f"{metrics.get('bcr_pct') if metrics.get('bcr_pct') is not None else '-'}%"),
        ("绿地率 (%)", f"{metrics.get('green_ratio_pct') if metrics.get('green_ratio_pct') is not None else '-'}%"),
        ("最大建筑高度 (m)", f"{metrics.get('max_height_m', 0.0):.1f}"),
        ("建筑栋数 (现状/拟建)", f"{metrics.get('existing_building_count', 0)} / {metrics.get('proposed_building_count', 0)}"),
        ("坐标参考系 (CRS)", str(meta.get("crs_epsg", "EPSG:4544"))),
        ("合规标识", origin_lbl),
    ]
    tbl_top = max_y
    col_split = tbl_x + tbl_w * 0.54
    for r_i, (k_lbl, v_lbl) in enumerate(metric_rows):
        y_top = tbl_top - r_i * row_h
        y_bot = y_top - row_h
        msp.add_lwpolyline(
            [(tbl_x, y_bot), (tbl_x + tbl_w, y_bot), (tbl_x + tbl_w, y_top), (tbl_x, y_top)],
            close=True,
            dxfattribs={"layer": "09_ANNOTATIONS"},
        )
        msp.add_line((col_split, y_bot), (col_split, y_top), dxfattribs={"layer": "09_ANNOTATIONS"})
        msp.add_text(_sanitize_dxf_text(k_lbl), dxfattribs={"layer": "09_ANNOTATIONS", "height": txt_h}).set_placement(
            (tbl_x + row_h * 0.25, y_bot + row_h * 0.28)
        )
        msp.add_text(_sanitize_dxf_text(v_lbl), dxfattribs={"layer": "09_ANNOTATIONS", "height": txt_h}).set_placement(
            (col_split + row_h * 0.25, y_bot + row_h * 0.28)
        )

    # 8. A3 Title Block + North Arrow + Scale Bar
    if include_titleblock:
        pad = dim_offset * 2.0
        frame_x0 = min_x - pad
        frame_y0 = min(min_y - pad, tbl_top - len(metric_rows) * row_h - row_h * 3.0)
        frame_x1 = tbl_x + tbl_w + pad * 0.6
        frame_y1 = max_y + pad * 0.8
        # Outer & inner A3 border
        msp.add_lwpolyline(
            [(frame_x0, frame_y0), (frame_x1, frame_y0), (frame_x1, frame_y1), (frame_x0, frame_y1)],
            close=True,
            dxfattribs={"layer": "10_TITLEBLOCK_A3"},
        )
        in_m = max(1.5, pad * 0.14)
        msp.add_lwpolyline(
            [(frame_x0 + in_m, frame_y0 + in_m), (frame_x1 - in_m, frame_y0 + in_m),
             (frame_x1 - in_m, frame_y1 - in_m), (frame_x0 + in_m, frame_y1 - in_m)],
            close=True,
            dxfattribs={"layer": "10_TITLEBLOCK_A3"},
        )
        # Bottom-right title block box
        tb_w = tbl_w
        tb_h = row_h * 3.2
        tb_x0 = frame_x1 - in_m - tb_w
        tb_y0 = frame_y0 + in_m
        msp.add_lwpolyline(
            [(tb_x0, tb_y0), (tb_x0 + tb_w, tb_y0), (tb_x0 + tb_w, tb_y0 + tb_h), (tb_x0, tb_y0 + tb_h)],
            close=True,
            dxfattribs={"layer": "10_TITLEBLOCK_A3"},
        )
        msp.add_text(
            _sanitize_dxf_text(f"UltimateDESIGN 总平面图 · {scene.get('title', scene.get('project_id'))}"),
            dxfattribs={"layer": "10_TITLEBLOCK_A3", "height": txt_h * 1.1},
        ).set_placement((tb_x0 + row_h * 0.3, tb_y0 + tb_h * 0.64))
        msp.add_text(
            _sanitize_dxf_text(f"项目:{scene.get('project_id')} | 坐标系:{meta.get('crs_epsg')} | 单位:米 (1:1)"),
            dxfattribs={"layer": "10_TITLEBLOCK_A3", "height": txt_h * 0.85},
        ).set_placement((tb_x0 + row_h * 0.3, tb_y0 + tb_h * 0.36))
        msp.add_text(
            _sanitize_dxf_text(f"{GB45438_STANDARD} | {origin_lbl} | A3 横版图框"),
            dxfattribs={"layer": "10_TITLEBLOCK_A3", "height": txt_h * 0.78},
        ).set_placement((tb_x0 + row_h * 0.3, tb_y0 + tb_h * 0.12))

        # North arrow (top-left inside frame)
        nx = frame_x0 + in_m + max(6.0, span_x * 0.05)
        ny = frame_y1 - in_m - max(8.0, span_y * 0.08)
        nr = max(3.0, min(span_x, span_y) * 0.035)
        msp.add_circle((nx, ny), nr, dxfattribs={"layer": "10_TITLEBLOCK_A3"})
        msp.add_lwpolyline(
            [(nx, ny + nr * 1.25), (nx - nr * 0.45, ny - nr * 0.7), (nx, ny - nr * 0.25), (nx + nr * 0.45, ny - nr * 0.7)],
            close=True,
            dxfattribs={"layer": "10_TITLEBLOCK_A3"},
        )
        msp.add_text("N", dxfattribs={"layer": "10_TITLEBLOCK_A3", "height": nr * 0.75}).set_placement((nx - nr * 0.3, ny + nr * 1.35))

        # Graphical scale bar (bottom-left inside frame)
        sb_x = frame_x0 + in_m + max(4.0, span_x * 0.03)
        sb_y = frame_y0 + in_m + max(3.5, row_h * 0.8)
        bar_len = 50.0 if span_x >= 150.0 else (20.0 if span_x >= 60.0 else 10.0)
        bar_h = max(1.0, bar_len * 0.06)
        msp.add_lwpolyline(
            [(sb_x, sb_y), (sb_x + bar_len, sb_y), (sb_x + bar_len, sb_y + bar_h), (sb_x, sb_y + bar_h)],
            close=True,
            dxfattribs={"layer": "10_TITLEBLOCK_A3"},
        )
        msp.add_line((sb_x + bar_len * 0.5, sb_y), (sb_x + bar_len * 0.5, sb_y + bar_h), dxfattribs={"layer": "10_TITLEBLOCK_A3"})
        msp.add_text(f"0        {bar_len * 0.5:.0f}m        {bar_len:.0f}m", dxfattribs={"layer": "10_TITLEBLOCK_A3", "height": txt_h * 0.8}).set_placement(
            (sb_x, sb_y + bar_h * 1.3)
        )

    stream = StringIO()
    doc.write(stream)
    dxf_text = stream.getvalue()
    dxf_bytes = dxf_text.encode("utf-8")

    rt: dict[str, Any] = {"passed": True, "dxf_version": "AC1024", "verified": False}
    if verify_roundtrip:
        doc_back = ezdxf.read(StringIO(dxf_text))
        msp_back = doc_back.modelspace()
        back_layers = {str(l.dxf.name) for l in doc_back.layers}
        missing_layers = sorted(set(CAD_2D_LAYERS.keys()) - back_layers)
        ent_counts: dict[str, int] = {}
        for e in msp_back:
            t = str(e.dxftype())
            ent_counts[t] = ent_counts.get(t, 0) + 1
        rt = {
            "passed": len(missing_layers) == 0 and sum(ent_counts.values()) > 0 and doc_back.dxfversion == "AC1024",
            "verified": True,
            "dxf_version": str(doc_back.dxfversion),
            "insunits": int(doc_back.header.get("$INSUNITS", 0)),
            "layer_count": len(CAD_2D_LAYERS),
            "missing_layers": missing_layers,
            "entity_counts": ent_counts,
            "total_entities": sum(ent_counts.values()),
            "hatch_count": ent_counts.get("HATCH", 0),
            "dimension_count": ent_counts.get("DIMENSION", 0),
            "use_projected_coords": use_projected_coords,
        }
        if not rt["passed"]:
            raise RuntimeError(f"CAD_2D_DXF_ROUNDTRIP_FAILED: {rt}")

    return dxf_bytes, rt


def export_cad_3d_dxf(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    use_projected_coords: bool = False,
    verify_roundtrip: bool = True,
) -> tuple[bytes, dict[str, Any]]:
    """Export AutoCAD R2010 (AC1024) UTF-8 3D DXF with true 3D `3DFACE` solid shells per layer."""
    ezdxf = _load_ezdxf()
    scene = normalize_scene_ir(scene_ir)
    meta = scene.get("metadata") or {}
    origin = (scene.get("transform") or {}).get("translate") or meta.get("local_origin_m") or [0.0, 0.0, 0.0]
    ox = float(origin[0]) if use_projected_coords else 0.0
    oy = float(origin[1]) if use_projected_coords else 0.0

    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 6
    doc.header["$MEASUREMENT"] = 1
    msp = doc.modelspace()

    for lyr_name, spec in CAD_3D_LAYERS.items():
        _add_layer_to_doc(doc, lyr_name, spec)

    # 3D site boundary polyline at z=0
    sb = scene.get("site_boundary")
    if isinstance(sb, dict) and sb.get("rings_local_m"):
        for ring in sb["rings_local_m"]:
            pts = [(round(float(p[0]) + ox, 3), round(float(p[1]) + oy, 3)) for p in ring]
            if len(pts) >= 2 and pts[0] == pts[-1]:
                pts = pts[:-1]
            if len(pts) >= 3:
                msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "01_BOUNDARY_3D", "elevation": 0.0})

    parts, mesh_stats = _compile_scene_parts(scene)
    face_count_by_layer: dict[str, int] = {}

    for part in parts:
        role = part.get("role")
        part_kind = part.get("part_kind")
        if role == "ground":
            continue
        elif role == "existing":
            layer = "05_PROPOSED_ROOF_3D" if part_kind == "roof" else "03_EXISTING_BLDG_3D"
        elif role == "proposed":
            if part_kind == "tower":
                layer = "05_PROPOSED_TOWER_3D"
            elif part_kind == "roof":
                layer = "05_PROPOSED_ROOF_3D"
            else:
                layer = "04_PROPOSED_PODIUM_3D"
        elif role == "road":
            layer = "06_ROAD_3D"
        elif role == "landscape":
            layer = "07_GREEN_WATER_3D"
        else:
            layer = "04_PROPOSED_PODIUM_3D"

        mesh = part["mesh"]
        verts = mesh.vertices
        for f in mesh.faces:
            v0 = verts[int(f[0])]
            v1 = verts[int(f[1])]
            v2 = verts[int(f[2])]
            p0 = (round(float(v0[0]) + ox, 4), round(float(v0[1]) + oy, 4), round(float(v0[2]), 4))
            p1 = (round(float(v1[0]) + ox, 4), round(float(v1[1]) + oy, 4), round(float(v1[2]), 4))
            p2 = (round(float(v2[0]) + ox, 4), round(float(v2[1]) + oy, 4), round(float(v2[2]), 4))
            msp.add_3dface((p0, p1, p2, p2), dxfattribs={"layer": layer})
            face_count_by_layer[layer] = face_count_by_layer.get(layer, 0) + 1

    stream = StringIO()
    doc.write(stream)
    dxf_text = stream.getvalue()
    dxf_bytes = dxf_text.encode("utf-8")

    rt: dict[str, Any] = {"passed": True, "dxf_version": "AC1024", "verified": False}
    if verify_roundtrip:
        doc_back = ezdxf.read(StringIO(dxf_text))
        msp_back = doc_back.modelspace()
        back_layers = {str(l.dxf.name) for l in doc_back.layers}
        missing_layers = sorted(set(CAD_3D_LAYERS.keys()) - back_layers)
        ent_counts: dict[str, int] = {}
        for e in msp_back:
            t = str(e.dxftype())
            ent_counts[t] = ent_counts.get(t, 0) + 1
        dface_cnt = ent_counts.get("3DFACE", 0)
        has_buildings = bool(scene.get("buildings"))
        rt = {
            "passed": len(missing_layers) == 0 and doc_back.dxfversion == "AC1024" and (dface_cnt > 0 or not has_buildings),
            "verified": True,
            "dxf_version": str(doc_back.dxfversion),
            "insunits": int(doc_back.header.get("$INSUNITS", 0)),
            "missing_layers": missing_layers,
            "entity_counts": ent_counts,
            "3dface_count": dface_cnt,
            "faces_by_layer": face_count_by_layer,
            "use_projected_coords": use_projected_coords,
            "mesh_stats": mesh_stats,
        }
        if not rt["passed"]:
            raise RuntimeError(f"CAD_3D_DXF_ROUNDTRIP_FAILED: {rt}")

    return dxf_bytes, rt


def build_cad_zip_bundle(
    scene_ir: dict[str, Any] | UrbanDesignSceneIR,
    *,
    mode: str = "both",
    include_titleblock: bool = True,
    include_hatch: bool = True,
    include_dims: bool = True,
    origin: str = "human",
) -> tuple[bytes, dict[str, Any]]:
    """Build complete AutoCAD ZIP bundle (`plan_2d.dxf`, `massing_3d.dxf`, `.prj`, `origin_meta.json`, GB 45438 metadata & receipt)."""
    scene = normalize_scene_ir(scene_ir)
    mode_clean = str(mode or "both").strip().lower()
    if mode_clean not in ("both", "2d", "3d"):
        raise ValueError(f"Unsupported CAD export mode: {mode!r} (expected 'both', '2d', or '3d')")

    meta = scene.get("metadata") or {}
    crs_epsg = str(meta.get("crs_epsg") or "EPSG:4544")
    crs_wkt = str(meta.get("crs_wkt") or CRS.from_user_input(crs_epsg).to_wkt("WKT1_ESRI"))
    scene_id = str(scene.get("scene_id") or "scene")
    project_id = str(scene.get("project_id") or "")

    files_to_zip: dict[str, bytes] = {}
    rt_2d: dict[str, Any] | None = None
    rt_3d: dict[str, Any] | None = None

    if mode_clean in ("both", "2d"):
        dxf_2d, rt_2d = export_cad_2d_dxf(
            scene,
            include_titleblock=include_titleblock,
            include_hatch=include_hatch,
            include_dims=include_dims,
            use_projected_coords=True,
            verify_roundtrip=True,
        )
        files_to_zip["plan_2d.dxf"] = dxf_2d

    if mode_clean in ("both", "3d"):
        dxf_3d, rt_3d = export_cad_3d_dxf(
            scene,
            use_projected_coords=False,
            verify_roundtrip=True,
        )
        files_to_zip["massing_3d.dxf"] = dxf_3d

    files_to_zip["projection.prj"] = crs_wkt.encode("utf-8")

    origin_meta = {
        "schema_version": scene.get("schema_version"),
        "scene_id": scene_id,
        "project_id": project_id,
        "scene_revision": scene.get("scene_revision", 1),
        "crs_epsg": crs_epsg,
        "referenceSystem": meta.get("referenceSystem"),
        "local_origin_m": meta.get("local_origin_m"),
        "transform": scene.get("transform"),
        "site_centroid_wgs84": meta.get("site_centroid_wgs84"),
        "plan_2d_coords": "cgcs2000_projected_meters",
        "massing_3d_coords": "local_meters_relative_to_local_origin_m",
        "insunits": 6,
        "dxf_version": "AC1024",
    }
    files_to_zip["origin_meta.json"] = json.dumps(origin_meta, ensure_ascii=False, indent=2).encode("utf-8")

    primary_bytes = files_to_zip.get("plan_2d.dxf") or files_to_zip.get("massing_3d.dxf") or b""
    gb_meta = build_gb45438_metadata(
        origin=origin if origin in ("human", "ai", "ai_edited") else "human",
        content_type="dxf",
        content_bytes=primary_bytes,
        project_id=project_id,
    )
    files_to_zip["gb45438_metadata.json"] = json.dumps(gb_meta, ensure_ascii=False, indent=2).encode("utf-8")

    audit_receipt = {
        "status": "ok",
        "mode": mode_clean,
        "scene_id": scene_id,
        "project_id": project_id,
        "target_crs": crs_epsg,
        "dxf_version": "AC1024",
        "layers_2d": list(CAD_2D_LAYERS.keys()),
        "layers_3d": list(CAD_3D_LAYERS.keys()),
        "roundtrip_2d": rt_2d,
        "roundtrip_3d": rt_3d,
        "metrics": scene.get("metrics") or {},
        "gb45438_standard": GB45438_STANDARD,
        "license_notice": OSM_ODBL_NOTICE,
    }
    files_to_zip["cad_audit_receipt.json"] = json.dumps(audit_receipt, ensure_ascii=False, indent=2).encode("utf-8")

    zbuf = BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in sorted(files_to_zip.keys()):
            zf.writestr(fname, files_to_zip[fname])
    zip_bytes = zbuf.getvalue()

    crs_tag = crs_epsg.replace(":", "_")
    filename = f"ud_cad_{scene_id}_{mode_clean}_{crs_tag}.zip"
    receipt = {
        "status": "ok",
        "mode": mode_clean,
        "scene_id": scene_id,
        "project_id": project_id,
        "filename": filename,
        "media_type": "application/zip",
        "target_crs": crs_epsg,
        "dxf_version": "AC1024",
        "bytes": len(zip_bytes),
        "content_sha256": sha256(zip_bytes).hexdigest(),
        "files": sorted(files_to_zip.keys()),
        "roundtrip_2d": rt_2d,
        "roundtrip_3d": rt_3d,
        "gb45438": gb_meta,
        "license_notice": OSM_ODBL_NOTICE,
    }
    return zip_bytes, receipt
