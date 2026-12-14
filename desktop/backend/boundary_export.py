"""Export the bound project's saved study area. Never initialize or repair a workspace here."""
from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from zipfile import ZIP_DEFLATED, ZipFile

import duckdb
from fastapi import HTTPException, Query, Response

from desktop.backend.project_layer_settings import LayerConflict, ProjectId, _active_dir, _checked_file


def _snapshot(engine, pid: str, revision: str):
    """The renderer may have only a limited subset. Read every original feature from the physical table."""
    with engine._lock:
        _active_dir(engine, pid)
        lock = engine._get_project_lock(pid)
    with lock, engine._lock:
        folder = _active_dir(engine, pid)
        work = _checked_file(folder / "workspace.duckdb")
        _checked_file(folder / "workspace.duckdb.wal")
        live = engine._connections.get(pid)
        if live is None or not work.is_file():
            raise HTTPException(409, "工程尚未加载，请先打开当前工程。")
        with closing(live.cursor()) as db:
            # Do not return a demo seed, an in-memory fallback, a view or another project's connection.
            path = db.execute("SELECT path FROM duckdb_databases() WHERE database_name=current_database()").fetchone()
            if not path or not path[0] or Path(path[0]).resolve() != work:
                raise HTTPException(409, "当前工程数据库不可用，请重新打开工程。")
            column = db.execute("""
                SELECT data_type FROM information_schema.columns JOIN information_schema.tables
                USING (table_catalog, table_schema, table_name)
                WHERE table_catalog=current_database() AND table_schema='main'
                AND table_name='boundary' AND table_type='BASE TABLE' AND column_name='geom'
            """).fetchone()
            if not column:
                raise HTTPException(404, "当前工程没有已保存的研究红线。")
            # Legacy untagged GEOMETRY columns also use the engine's WGS84 lon/lat contract.
            if column[0].upper() not in ("GEOMETRY", "GEOMETRY('OGC:CRS84')", "GEOMETRY('EPSG:4326')"):
                raise HTTPException(422, "研究红线不是 WGS84 经纬度数据。")
            rows = db.execute("SELECT id, name, ST_AsWKB(geom) FROM main.boundary ORDER BY id").fetchall()
            if not rows:
                raise HTTPException(404, "当前工程没有已保存的研究红线。")
            if any(not wkb for _, _, wkb in rows):
                raise HTTPException(422, "研究红线含空几何，未导出。")
            # Same order-independent WKB digest as SpatialEngineV2.get_project_viewport.
            current = db.execute("""
                SELECT md5(string_agg(sig, '' ORDER BY sig))
                FROM (SELECT md5(ST_AsWKB(geom)) AS sig FROM main.boundary)
            """).fetchone()[0]
            if revision != current:
                raise HTTPException(409, "研究红线已变更，请刷新后重试。")
            return rows


def _decode(rows):
    import shapely

    shapes = []
    for _, _, raw in rows:
        geom = shapely.from_wkb(raw)
        if (geom.geom_type not in ("Polygon", "MultiPolygon") or geom.is_empty or not geom.is_valid
                or shapely.get_coordinate_dimension(geom) != (3 if geom.has_z else 2)):
            raise HTTPException(422, "研究红线含无效或不支持的几何，未导出。")
        x0, y0, x1, y1 = geom.bounds
        if not (-180 <= x0 <= x1 <= 180 and -90 <= y0 <= y1 <= 90):
            raise HTTPException(422, "研究红线超出 WGS84 坐标范围。")
        shapes.append(geom)
    return shapes


def _geojson(rows, shapes) -> bytes:
    features = [
        {"type": "Feature", "properties": {"id": fid, "name": name}, "geometry": geom.__geo_interface__}
        for (fid, name, _), geom in zip(rows, shapes, strict=True)
    ]
    return json.dumps({"type": "FeatureCollection", "features": features}, allow_nan=False,
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _parts(shape):
    # ESRI stores shells clockwise, and one-part MultiPolygons can reopen as Polygon.
    polygons = shape.geoms if shape.geom_type == "MultiPolygon" else [shape]
    return sorted(p.normalize().wkb for p in polygons)


def _shapefile(rows, shapes) -> bytes:
    import geopandas as gpd
    import pyogrio

    if "w" not in pyogrio.list_drivers().get("ESRI Shapefile", ""):
        raise RuntimeError("No shapefile driver")
    if any(len((name or "").encode("utf-8")) > 254 for _, name, _ in rows):
        raise HTTPException(422, "红线名称超出 DBF 字段限制，请下载 GeoJSON 保留原文。")
    fields = {"id": [r[0] for r in rows], "name": [r[1] for r in rows]}
    frame = gpd.GeoDataFrame(fields, geometry=shapes, crs="EPSG:4326")
    with TemporaryDirectory(prefix="ud-boundary-") as temp:
        path = Path(temp) / "study_boundary.shp"
        pyogrio.write_dataframe(frame, path, driver="ESRI Shapefile", encoding="UTF-8")
        # Verify what was actually encoded, including holes, multipart grouping and exact vertices.
        decoded = pyogrio.read_dataframe(path)
        if (not decoded.crs or decoded.crs.to_epsg() != 4326 or len(decoded) != len(rows)
                or decoded["name"].fillna("").tolist() != [name or "" for name in fields["name"]]
                or any(_parts(a) != _parts(b) for a, b in zip(shapes, decoded.geometry, strict=True))):
            raise ValueError("Shapefile round trip mismatch")
        archive = BytesIO()
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
            for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                part = path.with_suffix(suffix)
                bundle.writestr(part.name, part.read_bytes())
        return archive.getvalue()


def download_study_boundary(
    project_id: ProjectId, revision: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")],
    format: Literal["geojson", "shp"],
) -> Response:
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    try:
        engine = get_spatial_engine_v2()
        rows = _snapshot(engine, project_id, revision)
        shapes = _decode(rows)
        if format == "shp":
            try:
                payload = _shapefile(rows, shapes)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(503, "无法无损导出 Shapefile，请改用 GeoJSON。") from exc
            suffix, media = "zip", "application/zip"
        else:
            payload = _geojson(rows, shapes)
            suffix, media = "geojson", "application/geo+json"
        # Driver work may take time; fail closed on a project or boundary change.
        if _snapshot(engine, project_id, revision) != rows:
            raise HTTPException(409, "研究红线已变更，请刷新后重试。")
    except LayerConflict as exc:
        raise HTTPException(409, "工程已切换，请刷新后重试。") from exc
    except (duckdb.Error, OSError, ImportError, TypeError, ValueError, KeyError) as exc:
        raise HTTPException(503, "无法读取当前工程的研究红线。") from exc
    filename = f"study_boundary_{project_id}_{revision}.{suffix}"
    return Response(payload, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })
