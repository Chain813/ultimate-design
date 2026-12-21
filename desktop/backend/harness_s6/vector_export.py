"""Transactional CGCS2000 (EPSG:4490 / 3-deg / 6-deg) vector export (GPKG/GeoJSON/SHP/DXF) & GDAL/OGR roundtrip."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import tempfile
from typing import Any
import zipfile

import geopandas as gpd
import pyogrio
from pyproj import CRS
from shapely import force_2d
from shapely.geometry import shape

from desktop.backend.harness_s6.compliance import (
    OSM_ODBL_NOTICE,
    build_gb45438_metadata,
    resolve_cgcs2000_crs,
)
from src.utils.vector_exporter import (
    export_multi_layer_dxf,
    read_dxf_with_declared_encoding,
)


def _fc_to_gdf(fc: dict[str, Any], source_crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    feats = fc.get("features") if isinstance(fc, dict) else None
    if not isinstance(feats, list) or not feats:
        raise ValueError("导出要素集合为空，至少需要 1 个合法几何要素。")
    records: list[dict[str, Any]] = []
    geoms = []
    for idx, f in enumerate(feats):
        g_raw = f.get("geometry")
        if not g_raw:
            continue
        g = force_2d(shape(g_raw))
        if g.is_empty or not g.is_valid:
            continue
        props = dict(f.get("properties") or {})
        clean: dict[str, Any] = {}
        for k, v in props.items():
            # Keep Shapefile 10-char friendly & GDAL scalar-safe attributes
            key_s = str(k)[:24]
            if v is None or isinstance(v, (str, int, float, bool)):
                clean[key_s] = v
            else:
                clean[key_s] = json.dumps(v, ensure_ascii=False)
        if "feature_ref" not in clean:
            clean["feature_ref"] = str(f.get("id") or f"feat_{idx + 1}")
        records.append(clean)
        geoms.append(g)
    if not geoms:
        raise ValueError("未找到有效几何要素。")
    return gpd.GeoDataFrame(records, geometry=geoms, crs=source_crs)


def _crs_matches(actual_crs: Any, expected_crs: str) -> tuple[bool, str]:
    """Compare actual and expected CRS strictly via pyproj EPSG code (fallback to CRS.equals)."""
    if not actual_crs or not expected_crs:
        return False, ""
    try:
        act = actual_crs if isinstance(actual_crs, CRS) else CRS.from_user_input(str(actual_crs))
        exp = CRS.from_user_input(str(expected_crs))
        act_epsg = act.to_epsg()
        exp_epsg = exp.to_epsg()
        canonical = f"EPSG:{act_epsg}" if act_epsg is not None else act.to_string()
        if act_epsg is not None and exp_epsg is not None:
            return int(act_epsg) == int(exp_epsg), canonical
        return bool(act.equals(exp)), canonical
    except Exception:
        return False, str(actual_crs)


def _classify_gb_dxf_layers(gdf_proj: gpd.GeoDataFrame) -> dict[str, gpd.GeoDataFrame]:
    """Partition projected GeoDataFrame into national GB/T 5-layer CAD structure."""
    buckets: dict[str, list[int]] = {
        "01_BOUNDARY": [],
        "02_EXISTING_BLDG": [],
        "03_PROPOSED_BLDG": [],
        "04_ROAD_CENTER": [],
        "05_GREEN_SPACE": [],
    }
    cols = set(gdf_proj.columns)
    for pos, (_, row) in enumerate(gdf_proj.iterrows()):
        geom = row.geometry
        gtype = getattr(geom, "geom_type", "")
        kind = str(row["kind"]).strip().lower() if "kind" in cols and row["kind"] is not None else ""
        op = str(row["op"]).strip().lower() if "op" in cols and row["op"] is not None else ""
        is_baseline = bool(row["baseline"]) if "baseline" in cols and row["baseline"] is not None else False
        has_height = ("height_m" in cols and row["height_m"] is not None and row["height_m"] == row["height_m"])

        if kind in ("boundary", "redline", "scope"):
            target = "01_BOUNDARY"
        elif kind in ("green", "park", "courtyard", "green_space", "plaza"):
            target = "05_GREEN_SPACE"
        elif kind in ("road", "street", "corridor", "work_line") or gtype in ("LineString", "MultiLineString"):
            target = "04_ROAD_CENTER"
        elif is_baseline or kind in ("building", "existing_building", "retained"):
            target = "02_EXISTING_BLDG"
        elif op == "massing" or has_height or kind in ("proposed_building", "massing", "plot", "parcel"):
            target = "03_PROPOSED_BLDG"
        else:
            target = "03_PROPOSED_BLDG"
        buckets[target].append(pos)

    return {
        layer: gdf_proj.iloc[indices].copy()
        for layer, indices in buckets.items()
        if indices
    }


def verify_vector_roundtrip(
    file_path: Path,
    *,
    fmt: str,
    expected_count: int,
    expected_crs: str,
    prj_path: Path | None = None,
) -> dict[str, Any]:
    """Automated GDAL/OGR (`pyogrio`) + `pyproj.CRS` roundtrip verification confirming feature count, validity, and exact CRS."""
    read_path = str(file_path)
    info = pyogrio.read_info(read_path)
    gdf_back = pyogrio.read_dataframe(read_path)
    actual_count = int(len(gdf_back))
    valid_count = int(gdf_back.geometry.notna().sum()) if len(gdf_back) else 0

    extra: dict[str, Any] = {}
    if fmt == "dxf":
        # Verify AC1021 UTF-8 DXF header/encoding & sidecar .prj exact CGCS2000 CRS match
        dxf_ver, dxf_cp, dxf_codec, _ = read_dxf_with_declared_encoding(file_path)
        extra["dxf_version"] = dxf_ver
        extra["dxf_codepage"] = dxf_cp
        extra["dxf_encoding"] = dxf_codec
        encoding_ok = dxf_ver == "AC1021" and dxf_cp.upper() in ("UTF-8", "UTF8")

        sidecar_prj = prj_path if prj_path is not None else file_path.with_suffix(".prj")
        crs_verified = False
        crs_actual = ""
        if sidecar_prj.is_file():
            prj_wkt = sidecar_prj.read_text(encoding="utf-8").strip()
            crs_verified, crs_actual = _crs_matches(CRS.from_wkt(prj_wkt), expected_crs) if prj_wkt else (False, "")
        extra["prj_verified"] = crs_verified
        count_ok = actual_count >= expected_count and encoding_ok
    else:
        raw_crs = info.get("crs") or gdf_back.crs
        crs_verified, crs_actual = _crs_matches(raw_crs, expected_crs)
        count_ok = actual_count == expected_count

    passed = bool(count_ok and valid_count >= expected_count and crs_verified)
    return {
        "passed": passed,
        "driver": info.get("driver"),
        "expected_count": expected_count,
        "actual_count": actual_count,
        "valid_geometry_count": valid_count,
        "expected_crs": expected_crs,
        "actual_crs": crs_actual,
        "crs_verified": crs_verified,
        **extra,
    }


def export_vector_cgcs2000(
    fc: dict[str, Any],
    *,
    fmt: str = "gpkg",
    crs_mode: str = "cgcs2000_3deg",
    explicit_epsg: str | int | None = None,
    origin: str = "human",
    project_id: str = "",
    layer_name: str = "harness_proposal",
) -> tuple[bytes, str, str, dict[str, Any]]:
    """Transactionally export GPKG / RFC-7946 GeoJSON / SHP(ZIP) / GB-T AC1021 DXF(ZIP) in CGCS2000 with roundtrip + provenance.

    Returns `(payload_bytes, filename, media_type, receipt_dict)`.
    """
    fmt_clean = str(fmt or "gpkg").strip().lower()
    if fmt_clean not in ("gpkg", "geojson", "shp", "dxf"):
        raise ValueError(f"不支持的矢量导出格式：{fmt_clean}（支持 gpkg / geojson / shp / dxf）")

    gdf_wgs = _fc_to_gdf(fc, source_crs="EPSG:4326")
    union_c = gdf_wgs.geometry.union_all().centroid
    requested_crs = resolve_cgcs2000_crs(
        crs_mode=crs_mode,
        centroid_lon=float(union_c.x),
        centroid_lat=float(union_c.y),
        explicit_epsg=explicit_epsg,
    )

    # RFC 7946 compliance for GeoJSON: always export geographic CGCS2000 (EPSG:4490) degrees
    crs_note = ""
    if fmt_clean == "geojson" and requested_crs != "EPSG:4490":
        target_crs = "EPSG:4490"
        crs_note = (
            f"GeoJSON 遵循 RFC 7946 地理经纬度规范，已以 CGCS2000 地理坐标系 (EPSG:4490) 导出；"
            f"如需 {requested_crs} 平面米制坐标请选用 GPKG / SHP / DXF。"
        )
    else:
        target_crs = requested_crs

    gdf_proj = gdf_wgs.to_crs(target_crs)
    expected_count = len(gdf_proj)
    crs_tag = target_crs.replace(":", "_")
    dxf_extra: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="s6_vec_") as td:
        tmp_dir = Path(td)
        if fmt_clean == "gpkg":
            out_file = tmp_dir / f"{layer_name}.gpkg"
            pyogrio.write_dataframe(gdf_proj, str(out_file), driver="GPKG", layer=layer_name)
            rt = verify_vector_roundtrip(out_file, fmt="gpkg", expected_count=expected_count, expected_crs=target_crs)
            payload = out_file.read_bytes()
            filename, media_type = f"{layer_name}_{crs_tag}.gpkg", "application/geopackage+sqlite3"

        elif fmt_clean == "geojson":
            out_file = tmp_dir / f"{layer_name}.geojson"
            pyogrio.write_dataframe(gdf_proj, str(out_file), driver="GeoJSON")
            rt = verify_vector_roundtrip(out_file, fmt="geojson", expected_count=expected_count, expected_crs=target_crs)
            # Attach GB 45438-2025 + CGCS2000 CRS + license metadata to GeoJSON envelope cleanly
            gj_raw = out_file.read_text(encoding="utf-8")
            gj = json.loads(gj_raw)
            gb = build_gb45438_metadata(origin=origin, content_type="geojson", content_text=gj_raw, project_id=project_id)
            gj["metadata"] = {
                "target_crs": target_crs,
                "requested_crs": requested_crs,
                "rfc7946_compliant": True,
                "crs_note": crs_note,
                "gb45438": gb,
                "license_notice": OSM_ODBL_NOTICE,
                "roundtrip": rt,
            }
            payload = json.dumps(gj, ensure_ascii=False).encode("utf-8")
            filename, media_type = f"{layer_name}_{crs_tag}.geojson", "application/geo+json"

        elif fmt_clean == "shp":
            shp_dir = tmp_dir / "shp_bundle"
            shp_dir.mkdir()
            out_shp = shp_dir / f"{layer_name}.shp"
            # Truncate column names to <= 10 chars for strict ESRI Shapefile DBF compliance
            gdf_shp = gdf_proj.copy()
            used: set[str] = set()
            renames: dict[str, str] = {}
            for col in gdf_shp.columns:
                if col == "geometry":
                    continue
                base = str(col)[:8]
                cand = base
                idx = 1
                while cand.lower() in used:
                    cand = f"{base[:7]}{idx}"
                    idx += 1
                used.add(cand.lower())
                renames[col] = cand
            gdf_shp = gdf_shp.rename(columns=renames)
            pyogrio.write_dataframe(gdf_shp, str(out_shp), driver="ESRI Shapefile", encoding="UTF-8")
            rt = verify_vector_roundtrip(out_shp, fmt="shp", expected_count=expected_count, expected_crs=target_crs)
            gb = build_gb45438_metadata(origin=origin, content_type="shp", content_bytes=out_shp.read_bytes(), project_id=project_id)
            manifest = {"target_crs": target_crs, "roundtrip": rt, "gb45438": gb, "license_notice": OSM_ODBL_NOTICE}
            (shp_dir / "LICENSE_AND_PROVENANCE.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            zbuf = BytesIO()
            with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in sorted(shp_dir.iterdir()):
                    zf.write(p, arcname=p.name)
            payload = zbuf.getvalue()
            filename, media_type = f"{layer_name}_{crs_tag}_shp.zip", "application/zip"

        else:  # dxf — route through GB/T 5-layer AC1021 UTF-8 exporter + real .prj + LICENSE_AND_PROVENANCE.json ZIP bundle
            dxf_dir = tmp_dir / "dxf_bundle"
            dxf_dir.mkdir()
            out_dxf = dxf_dir / f"{layer_name}.dxf"
            out_prj = dxf_dir / f"{layer_name}.prj"

            layer_gdfs = _classify_gb_dxf_layers(gdf_proj)
            dxf_report: dict[str, Any] = {}
            export_multi_layer_dxf(
                layer_gdfs,
                str(out_dxf),
                to_metric=False,
                target_crs=target_crs,
                dxf_version="AC1021",
                report_out=dxf_report,
            )
            out_prj.write_text(CRS.from_user_input(target_crs).to_wkt("WKT1_ESRI"), encoding="utf-8")

            rt = verify_vector_roundtrip(
                out_dxf,
                fmt="dxf",
                expected_count=expected_count,
                expected_crs=target_crs,
                prj_path=out_prj,
            )
            gb = build_gb45438_metadata(origin=origin, content_type="dxf", content_bytes=out_dxf.read_bytes(), project_id=project_id)
            manifest = {
                "target_crs": target_crs,
                "dxf_version": dxf_report.get("acad_version", "AC1021"),
                "dxf_codepage": dxf_report.get("codepage", "UTF-8"),
                "dxf_layers": sorted(layer_gdfs.keys()),
                "dxf_report": dxf_report,
                "roundtrip": rt,
                "gb45438": gb,
                "license_notice": OSM_ODBL_NOTICE,
            }
            (dxf_dir / "LICENSE_AND_PROVENANCE.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            zbuf = BytesIO()
            with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in sorted(dxf_dir.iterdir()):
                    zf.write(p, arcname=p.name)
            payload = zbuf.getvalue()
            filename, media_type = f"{layer_name}_{crs_tag}_dxf.zip", "application/zip"
            dxf_extra = {
                "dxf_version": dxf_report.get("acad_version", "AC1021"),
                "dxf_codepage": dxf_report.get("codepage", "UTF-8"),
                "dxf_layers": sorted(layer_gdfs.keys()),
            }

    if not rt["passed"]:
        raise RuntimeError(f"GDAL/OGR 往返校验未通过：{rt}")

    gb_final = build_gb45438_metadata(origin=origin, content_type=fmt_clean, content_bytes=payload, project_id=project_id)
    receipt = {
        "status": "ok",
        "format": fmt_clean,
        "filename": filename,
        "media_type": media_type,
        "target_crs": target_crs,
        "requested_crs": requested_crs,
        "crs_note": crs_note,
        "feature_count": expected_count,
        "bytes": len(payload),
        "roundtrip": rt,
        "gb45438": gb_final,
        "license_notice": OSM_ODBL_NOTICE,
        **dxf_extra,
    }
    return payload, filename, media_type, receipt
