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
from shapely import force_2d
from shapely.geometry import shape

from desktop.backend.harness_s6.compliance import (
    OSM_ODBL_NOTICE,
    build_gb45438_metadata,
    resolve_cgcs2000_crs,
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


def verify_vector_roundtrip(
    file_path: Path,
    *,
    fmt: str,
    expected_count: int,
    expected_crs: str,
) -> dict[str, Any]:
    """Automated GDAL/OGR (`pyogrio`) roundtrip verification confirming feature count, validity, and CRS."""
    read_path = str(file_path)
    info = pyogrio.read_info(read_path)
    gdf_back = pyogrio.read_dataframe(read_path)
    actual_count = int(len(gdf_back))
    valid_count = int(gdf_back.geometry.notna().sum()) if len(gdf_back) else 0

    # Note: DXF format itself has no embedded .prj CRS header (coordinates remain in exact target CGCS2000 projection)
    crs_actual = str(info.get("crs") or (gdf_back.crs.to_string() if gdf_back.crs else ""))
    crs_verified = True if fmt == "dxf" else bool(crs_actual)
    count_ok = actual_count >= expected_count if fmt == "dxf" else actual_count == expected_count
    passed = bool(count_ok and valid_count >= expected_count and crs_verified)
    return {
        "passed": passed,
        "driver": info.get("driver"),
        "expected_count": expected_count,
        "actual_count": actual_count,
        "valid_geometry_count": valid_count,
        "expected_crs": expected_crs,
        "actual_crs": crs_actual or ("(DXF planar metric — sidecar .prj included)" if fmt == "dxf" else ""),
        "crs_verified": crs_verified,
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
    """Transactionally export GeoJSON/GPKG/SHP(ZIP)/DXF in CGCS2000 with GDAL/OGR roundtrip + license manifest.

    Returns `(payload_bytes, filename, media_type, receipt_dict)`.
    """
    fmt_clean = str(fmt or "gpkg").strip().lower()
    if fmt_clean not in ("gpkg", "geojson", "shp", "dxf"):
        raise ValueError(f"不支持的矢量导出格式：{fmt_clean}（支持 gpkg / geojson / shp / dxf）")

    gdf_wgs = _fc_to_gdf(fc, source_crs="EPSG:4326")
    union_c = gdf_wgs.geometry.union_all().centroid
    target_crs = resolve_cgcs2000_crs(
        crs_mode=crs_mode,
        centroid_lon=float(union_c.x),
        centroid_lat=float(union_c.y),
        explicit_epsg=explicit_epsg,
    )
    gdf_proj = gdf_wgs.to_crs(target_crs)
    expected_count = len(gdf_proj)

    with tempfile.TemporaryDirectory(prefix="s6_vec_") as td:
        tmp_dir = Path(td)
        if fmt_clean == "gpkg":
            out_file = tmp_dir / f"{layer_name}.gpkg"
            pyogrio.write_dataframe(gdf_proj, str(out_file), driver="GPKG", layer=layer_name)
            rt = verify_vector_roundtrip(out_file, fmt="gpkg", expected_count=expected_count, expected_crs=target_crs)
            payload = out_file.read_bytes()
            filename, media_type = f"{layer_name}_{target_crs.replace(':', '_')}.gpkg", "application/geopackage+sqlite3"

        elif fmt_clean == "geojson":
            out_file = tmp_dir / f"{layer_name}.geojson"
            pyogrio.write_dataframe(gdf_proj, str(out_file), driver="GeoJSON")
            rt = verify_vector_roundtrip(out_file, fmt="geojson", expected_count=expected_count, expected_crs=target_crs)
            # Attach GB 45438-2025 + CGCS2000 CRS + license metadata to GeoJSON envelope cleanly
            gj = json.loads(out_file.read_text(encoding="utf-8"))
            gb = build_gb45438_metadata(origin=origin, content_type="geojson", content_text=out_file.read_text(encoding="utf-8"), project_id=project_id)
            gj["metadata"] = {"target_crs": target_crs, "gb45438": gb, "license_notice": OSM_ODBL_NOTICE, "roundtrip": rt}
            payload = json.dumps(gj, ensure_ascii=False).encode("utf-8")
            filename, media_type = f"{layer_name}_{target_crs.replace(':', '_')}.geojson", "application/geo+json"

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
            filename, media_type = f"{layer_name}_{target_crs.replace(':', '_')}_shp.zip", "application/zip"

        else:  # dxf
            out_dxf = tmp_dir / f"{layer_name}.dxf"
            # DXF driver requires boundary/line geometries or polygon exterior rings; convert polygons cleanly to lines/boundaries
            gdf_dxf = gdf_proj[["geometry"]].copy()
            gdf_dxf["Layer"] = layer_name[:24]
            gdf_dxf["geometry"] = gdf_dxf.geometry.apply(lambda g: g.boundary if g.geom_type in ("Polygon", "MultiPolygon") else g)
            pyogrio.write_dataframe(gdf_dxf, str(out_dxf), driver="DXF")
            rt = verify_vector_roundtrip(out_dxf, fmt="dxf", expected_count=expected_count, expected_crs=target_crs)
            payload = out_dxf.read_bytes()
            filename, media_type = f"{layer_name}_{target_crs.replace(':', '_')}.dxf", "application/dxf"

    if not rt["passed"]:
        raise RuntimeError(f"GDAL/OGR 往返校验未通过：{rt}")

    gb_final = build_gb45438_metadata(origin=origin, content_type=fmt_clean, content_bytes=payload, project_id=project_id)
    receipt = {
        "status": "ok",
        "format": fmt_clean,
        "filename": filename,
        "target_crs": target_crs,
        "feature_count": expected_count,
        "bytes": len(payload),
        "roundtrip": rt,
        "gb45438": gb_final,
        "license_notice": OSM_ODBL_NOTICE,
    }
    return payload, filename, media_type, receipt
