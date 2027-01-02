"""B2+ Three-Domain OSM Context Mounting & Materialized Spatial Masking Fusion for DuckDB Spatial.

Architecture:
  - Domain 1 (Authoritative User Tables): `buildings`, `roads`, `landuse`, `water`, `rails`, `boundary`, `plots`
    NEVER modified by OSM context. Quantitative site metrics (FAR, BCR, landuse balance) read ONLY Domain 1.
  - Domain 2 (Derived OSM Context Tables): `osm_context_{buildings,roads,landuse,water,rails}`
    Spatially clipped from downloaded provincial OSM shapefiles (1-8 km buffer around project),
    tagged with `data_year`, `snapshot_date`, `height_estimated`, and `bridge/tunnel/layer`.
  - Domain 3 (Materialized Render/Topology Fusion Tables): `fused_mvt_{buildings,roads,landuse,water,rails}`
    Built ONCE on mount or user-layer change (NOT per MVT tile request!) using DuckDB Spatial:
      - Respects explicit layer coverage status (`missing`, `complete`, `confirmed_empty`)
      - Supports transition-band controls: `mask_expand_m` (0-15 m) and OSM-only `dx_m`/`dy_m` shift
      - Buildings: non-destructive exclusion (centroid outside mask + non-intersecting user buildings)
      - Landuse / Water: `ST_CollectionExtract(ST_Difference(ST_MakeValid(geom), mask), 3)` + area filter
      - Roads / Rails: `UNNEST(ST_Dump(ST_CollectionExtract(ST_Difference(ST_MakeValid(geom), mask), 2)))`
        so cross-redline lines split into separate LINESTRINGs (no graph teleportation!).
"""

from __future__ import annotations

from datetime import date
import json
import logging
import math
from pathlib import Path
import time
from typing import Any

import duckdb
import pyogrio
from shapely.geometry import shape

logger = logging.getLogger("ultimateDESIGN.osm_context_fusion")

FUSABLE_LAYERS: tuple[str, ...] = ("buildings", "landuse", "roads", "rails", "water")
VALID_COVERAGE_STATES = frozenset({"auto", "complete", "missing", "confirmed_empty"})

# Estimated context building heights (meters) when Geofabrik free SHP lacks height/levels
OSM_BUILDING_TYPE_HEIGHT_M: dict[str, float] = {
    "apartments": 21.0,
    "residential": 16.0,
    "office": 28.0,
    "commercial": 22.0,
    "retail": 12.0,
    "hotel": 26.0,
    "hospital": 20.0,
    "university": 18.0,
    "school": 14.0,
    "college": 16.0,
    "public": 16.0,
    "civic": 18.0,
    "industrial": 9.5,
    "warehouse": 9.0,
    "factory": 10.0,
    "house": 6.5,
    "detached": 6.5,
    "villa": 7.5,
    "shed": 4.0,
    "garage": 3.5,
    "garages": 3.5,
    "roof": 5.0,
    "greenhouse": 4.0,
    "church": 14.0,
    "temple": 12.0,
    "train_station": 16.0,
    "transportation": 14.0,
    "stadium": 22.0,
}

OSM_LANDUSE_COLOR_MAP: dict[str, tuple[str, str, str]] = {
    "residential": ("居住用地", "R", "#fde68a"),
    "commercial": ("商业用地", "B", "#fca5a5"),
    "retail": ("商业用地", "B1", "#fca5a5"),
    "industrial": ("工业用地", "M", "#d8b4fe"),
    "park": ("公园绿地", "G1", "#86efac"),
    "forest": ("林地绿地", "G", "#4ade80"),
    "grass": ("绿地", "G", "#bbf7d0"),
    "meadow": ("草地", "G", "#bbf7d0"),
    "recreation_ground": ("公园绿地", "G1", "#86efac"),
    "cemetery": ("绿地", "G", "#a7f3d0"),
    "farmland": ("农林用地", "E", "#d9f99d"),
    "military": ("特殊用地", "H", "#cbd5e1"),
}

OSM_ROAD_LEVEL_MAP: dict[str, tuple[int, str]] = {
    "motorway": (1, "高速公路"), "motorway_link": (1, "高速匝道"),
    "trunk": (1, "快速路"), "trunk_link": (1, "快速路匝道"),
    "primary": (1, "主干路"), "primary_link": (1, "主干路匝道"),
    "secondary": (2, "次干路"), "secondary_link": (2, "次干路匝道"),
    "tertiary": (2, "支路"), "tertiary_link": (2, "支路"),
    "residential": (3, "居住区道路"), "unclassified": (3, "一般道路"),
    "living_street": (3, "生活性街道"), "service": (3, "内部通道"),
    "pedestrian": (4, "步行街"), "footway": (4, "步行道"),
    "cycleway": (4, "非机动车道"), "path": (4, "小径"), "steps": (4, "台阶"),
}


def _table_exists(conn: duckdb.DuckDBPyConnection, name: str) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
        [name],
    ).fetchone()
    return bool(row and int(row[0]) > 0)


def _table_count(conn: duckdb.DuckDBPyConnection, name: str) -> int:
    if not _table_exists(conn, name):
        return 0
    row = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()
    return int(row[0]) if row else 0


def _table_columns(conn: duckdb.DuckDBPyConnection, name: str) -> set[str]:
    if not _table_exists(conn, name):
        return set()
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'main' AND table_name = ?",
        [name],
    ).fetchall()
    return {str(r[0]).lower() for r in rows}


def _meters_to_deg(meters: float, lat_deg: float) -> tuple[float, float]:
    clamped = max(-85.0, min(85.0, float(lat_deg)))
    dlat = float(meters) / 111132.95
    dlon = float(meters) / (111319.49 * max(0.05, math.cos(math.radians(clamped))))
    return dlon, dlat


def resolve_project_bbox(conn: duckdb.DuckDBPyConnection) -> tuple[float, float, float, float] | None:
    """Compute WGS-84 bounding box of the project from `boundary` or fallback user layers."""
    for tbl in ("boundary", "plots", "roads", "buildings", "landuse"):
        if _table_count(conn, tbl) > 0:
            row = conn.execute(
                f'SELECT MIN(min_lon), MIN(min_lat), MAX(max_lon), MAX(max_lat) FROM "{tbl}"'
            ).fetchone()
            if row and all(v is not None and math.isfinite(float(v)) for v in row):
                return (float(row[0]), float(row[1]), float(row[2]), float(row[3]))
    return None


def load_osm_context_meta(conn: duckdb.DuckDBPyConnection) -> dict[str, Any] | None:
    """Load persisted OSM context metadata from `stage_bus` if present."""
    if not _table_exists(conn, "stage_bus"):
        return None
    row = conn.execute(
        "SELECT payload_json FROM stage_bus WHERE stage_code = '00' AND key = 'osm_context_meta'"
    ).fetchone()
    if not row or not row[0]:
        return None
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _save_osm_context_meta(conn: duckdb.DuckDBPyConnection, meta: dict[str, Any] | None) -> None:
    if meta is None:
        conn.execute("DELETE FROM stage_bus WHERE stage_code = '00' AND key = 'osm_context_meta'")
    else:
        conn.execute(
            "INSERT OR REPLACE INTO stage_bus VALUES ('00', 'osm_context_meta', ?, ?)",
            [json.dumps(meta, ensure_ascii=False), time.time()],
        )


def _resolve_layer_coverage_status(
    conn: duckdb.DuckDBPyConnection,
    layer: str,
    user_count: int,
    layer_states: dict[str, str] | None,
) -> str:
    """Return effective coverage status: 'complete' | 'missing' | 'confirmed_empty'."""
    explicit = ((layer_states or {}).get(layer) or "auto").strip().lower()
    if explicit == "confirmed_empty":
        return "confirmed_empty"
    if explicit == "missing":
        return "missing"
    if explicit == "complete":
        return "complete" if (user_count > 0 or _table_count(conn, "boundary") > 0) else "missing"
    return "complete" if user_count > 0 else "missing"


def _normalize_table_crs84(conn: duckdb.DuckDBPyConnection, table_name: str) -> None:
    """Ensure `geom` column carries uniform OGC:CRS84 metadata (DuckDB 2.0+ strict CRS matching)."""
    try:
        desc = conn.execute(f'DESCRIBE "{table_name}"').fetchall()
        for r in desc:
            if str(r[0]).lower() == "geom" and "OGC:CRS84" not in str(r[1]).upper():
                conn.execute(
                    f'CREATE OR REPLACE TABLE "{table_name}" AS '
                    f"SELECT * REPLACE (ST_SetCRS(geom, 'OGC:CRS84') AS geom) FROM \"{table_name}\""
                ).fetchall()
                break
    except Exception as exc:
        logger.warning("CRS OGC:CRS84 normalization skipped for table %s: %s", table_name, exc)


def _build_mask_table(
    conn: duckdb.DuckDBPyConnection,
    layer: str,
    status: str,
    mask_expand_m: float,
    ref_lat: float,
) -> bool:
    """Populate temporary table `_fusion_mask(geom)` for `layer`. Return True if mask is non-empty."""
    conn.execute("DROP TABLE IF EXISTS _fusion_mask")
    if status == "missing":
        return False

    expand_deg_x, expand_deg_y = _meters_to_deg(max(0.0, float(mask_expand_m)), ref_lat)
    expand_deg = 0.5 * (expand_deg_x + expand_deg_y)

    # Prefer authoritative `boundary` polygon whenever present
    if _table_count(conn, "boundary") > 0:
        buf_expr = (
            f"ST_Buffer(ST_MakeValid(ST_Union_Agg(ST_MakeValid(geom))), {expand_deg})"
            if expand_deg > 1e-8
            else "ST_MakeValid(ST_Union_Agg(ST_MakeValid(geom)))"
        )
        conn.execute(
            f"""
            CREATE TEMP TABLE _fusion_mask AS
            SELECT ST_SetCRS(ST_CollectionExtract({buf_expr}, 3), 'OGC:CRS84') AS geom
            FROM boundary
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
            """
        )
        row = conn.execute("SELECT COUNT(*) FROM _fusion_mask WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)").fetchone()
        return bool(row and int(row[0]) > 0)

    # No boundary table: build fast envelope mask from user layer (avoid O(N) ST_Union_Agg on 110k rows)
    user_cnt = _table_count(conn, layer)
    if user_cnt == 0:
        return False
    fallback_pad = max(expand_deg, _meters_to_deg(15.0, ref_lat)[0])
    if user_cnt <= 2500:
        conn.execute(
            f"""
            CREATE TEMP TABLE _fusion_mask AS
            SELECT ST_SetCRS(
                ST_CollectionExtract(
                    ST_Buffer(ST_ConvexHull(ST_Collect(list(ST_MakeValid(geom)))), {fallback_pad}),
                    3
                ),
                'OGC:CRS84'
            ) AS geom
            FROM "{layer}"
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
            """
        )
    else:
        conn.execute(
            f"""
            CREATE TEMP TABLE _fusion_mask AS
            SELECT ST_SetCRS(
                ST_MakeEnvelope(
                    MIN(min_lon) - {fallback_pad},
                    MIN(min_lat) - {fallback_pad},
                    MAX(max_lon) + {fallback_pad},
                    MAX(max_lat) + {fallback_pad}
                ),
                'OGC:CRS84'
            ) AS geom
            FROM "{layer}"
            """
        )
    row = conn.execute("SELECT COUNT(*) FROM _fusion_mask WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)").fetchone()
    return bool(row and int(row[0]) > 0)


def _save_parquet(conn: duckdb.DuckDBPyConnection, table_name: str, pq_path: Path) -> None:
    try:
        pq_path.parent.mkdir(parents=True, exist_ok=True)
        posix = str(pq_path.resolve()).replace("\\", "/")
        conn.execute(f"COPY (SELECT * FROM \"{table_name}\") TO '{posix}' (FORMAT PARQUET)")
    except Exception as exc:
        logger.debug("Parquet cache write skipped for %s: %s", table_name, exc)


def _estimate_building_height(btype: Any) -> float:
    key = str(btype or "").strip().lower()
    return float(OSM_BUILDING_TYPE_HEIGHT_M.get(key, 12.0))


def _load_clipped_shp_to_temp_geojson(
    shp_path: Path,
    bbox: tuple[float, float, float, float],
    dx_deg: float,
    dy_deg: float,
    tmp_path: Path,
    max_features: int = 80000,
) -> int:
    """Fast bbox-clipped Shapefile read via pyogrio with optional OSM-only translation."""
    if not shp_path.is_file():
        return 0
    gdf = pyogrio.read_dataframe(shp_path, bbox=bbox)
    if gdf is None or len(gdf) == 0:
        return 0
    if len(gdf) > max_features:
        gdf = gdf.iloc[:max_features].copy()
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        # Guard against falsely defined projected CRS when coordinates are actually lon/lat degrees
        b = gdf.total_bounds
        if -180.5 <= b[0] <= 180.5 and -90.5 <= b[1] <= 90.5 and -180.5 <= b[2] <= 180.5 and -90.5 <= b[3] <= 90.5:
            gdf = gdf.set_crs("EPSG:4326", allow_override=True)
        else:
            gdf = gdf.to_crs("EPSG:4326")
    if abs(dx_deg) > 1e-9 or abs(dy_deg) > 1e-9:
        from shapely.affinity import translate

        gdf["geometry"] = gdf.geometry.apply(lambda g: translate(g, xoff=dx_deg, yoff=dy_deg) if g is not None else g)
    gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)]
    if len(gdf) == 0:
        return 0
    gdf.to_file(tmp_path, driver="GeoJSON")
    return len(gdf)


def _osm_dates(year: Any, snapshot: Any) -> tuple[str, str]:
    """Keep provided precision. A year is not evidence for a particular month."""
    year, snapshot = str(year or "").strip(), str(snapshot or "").strip()
    year = year if len(year) == 4 and year.isdigit() and year != "0000" else ""
    if len(snapshot) == 4 and snapshot.isdigit():
        snapshot_year, snapshot = snapshot, ""
    elif len(snapshot) in (7, 10):
        try:
            snapshot_year = date.fromisoformat(snapshot + ("-01" if len(snapshot) == 7 else "")).isoformat()[:4]
        except ValueError:
            return year, ""
    else:
        return year, ""
    if year and year != snapshot_year:
        raise ValueError("OSM 数据年份与快照日期冲突，请核对数据来源。")
    return year or snapshot_year, snapshot


def mount_osm_context_layers(
    conn: duckdb.DuckDBPyConnection,
    pq_dir: Path,
    osm_dir: Path,
    *,
    buffer_m: float = 2000.0,
    dx_m: float = 0.0,
    dy_m: float = 0.0,
    mask_expand_m: float = 0.0,
    layer_states: dict[str, str] | None = None,
    data_year: str = "",
    snapshot_date: str = "",
    province_id: str = "",
    region_name: str = "",
    explicit_bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Clip provincial OSM shapefiles around the active project and materialize fused MVT layers."""
    osm_path = Path(osm_dir)
    if not osm_path.is_dir():
        raise FileNotFoundError(f"OSM 省级数据目录不存在：{osm_path}")

    # Auto-read dataset_metadata.json if present for accurate year/date attribution
    meta_file = osm_path / "dataset_metadata.json"
    if meta_file.is_file():
        try:
            disk_meta = json.loads(meta_file.read_text(encoding="utf-8"))
            data_year = data_year or str(disk_meta.get("data_year", ""))
            snapshot_date = snapshot_date or str(disk_meta.get("snapshot_date", ""))
            province_id = province_id or str(disk_meta.get("province_id", ""))
            region_name = region_name or str(disk_meta.get("region", ""))
        except Exception:
            pass
    data_year, snapshot_date = _osm_dates(data_year, snapshot_date)

    base_bbox = explicit_bbox if explicit_bbox is not None else resolve_project_bbox(conn)
    if base_bbox is None:
        raise ValueError("当前项目没有任何空间红线或底图图层，无法确定 OSM 周边裁切范围。")

    buf_m = max(300.0, min(8000.0, float(buffer_m)))
    center_lat = 0.5 * (base_bbox[1] + base_bbox[3])
    pad_lon, pad_lat = _meters_to_deg(buf_m, center_lat)
    dx_deg, dy_deg = _meters_to_deg(float(dx_m), center_lat)
    # Shift query bbox opposite to translation so post-shift coverage fills the full expanded bbox
    clip_bbox = (
        base_bbox[0] - pad_lon - dx_deg,
        base_bbox[1] - pad_lat - dy_deg,
        base_bbox[2] + pad_lon - dx_deg,
        base_bbox[3] + pad_lat - dy_deg,
    )

    from tempfile import TemporaryDirectory

    # Defensively ensure geographic spheroid functions interpret flipped (lat, lon) consistently
    try:
        conn.execute("SET geometry_always_xy = false")
    except Exception:
        pass

    counts: dict[str, int] = {}
    with TemporaryDirectory(prefix="osm-ctx-") as tmp:
        tmp_dir = Path(tmp)

        # Phase 1: Clip all 5 shapefiles into temp GeoJSONs BEFORE touching existing DuckDB tables/parquets
        # so a wrong-province 0-feature mount never destroys an existing active mount!
        b_tmp = tmp_dir / "buildings.geojson"
        r_tmp = tmp_dir / "roads.geojson"
        lu_tmp = tmp_dir / "landuse.geojson"
        w_tmp = tmp_dir / "water.geojson"
        rl_tmp = tmp_dir / "rails.geojson"

        b_cnt = _load_clipped_shp_to_temp_geojson(osm_path / "gis_osm_buildings_a_free_1.shp", clip_bbox, dx_deg, dy_deg, b_tmp)
        r_cnt = _load_clipped_shp_to_temp_geojson(osm_path / "gis_osm_roads_free_1.shp", clip_bbox, dx_deg, dy_deg, r_tmp)
        lu_cnt = _load_clipped_shp_to_temp_geojson(osm_path / "gis_osm_landuse_a_free_1.shp", clip_bbox, dx_deg, dy_deg, lu_tmp)
        w_cnt = _load_clipped_shp_to_temp_geojson(osm_path / "gis_osm_water_a_free_1.shp", clip_bbox, dx_deg, dy_deg, w_tmp)
        rl_cnt = _load_clipped_shp_to_temp_geojson(osm_path / "gis_osm_railways_free_1.shp", clip_bbox, dx_deg, dy_deg, rl_tmp)

        if (b_cnt + r_cnt + lu_cnt + w_cnt + rl_cnt) == 0:
            raise ValueError(
                f"所选 OSM 省包（{region_name or province_id or osm_path.name}）在当前项目周边 {int(buf_m)} m "
                "范围内未检索到任何建筑、道路、用地或水系要素（请确认所选省份与当前项目所在城市一致）。"
            )

        # Phase 2: Atomic replacement of osm_context_* tables & parquets
        # 1. Buildings
        conn.execute("DROP TABLE IF EXISTS osm_context_buildings")
        if b_cnt > 0:
            posix = str(b_tmp.resolve()).replace("\\", "/")
            # Map OSM `type` to estimated context height cleanly in SQL CASE
            when_clauses = " ".join(
                f"WHEN LOWER(COALESCE(CAST(type AS VARCHAR), '')) = '{k}' THEN {v}"
                for k, v in OSM_BUILDING_TYPE_HEIGHT_M.items()
            )
            conn.execute(
                f"""
                CREATE TABLE osm_context_buildings AS
                SELECT
                    CAST(10000000 + row_number() OVER () AS INTEGER) AS bldg_id,
                    ROUND((CASE {when_clauses} ELSE 12.0 END) / 3.2, 1) AS floor,
                    CAST(CASE {when_clauses} ELSE 12.0 END AS DOUBLE) AS height_m,
                    TRUE AS height_estimated,
                    TRUE AS floor_estimated,
                    'osm_type_estimate' AS height_method,
                    CAST(0.35 AS DOUBLE) AS height_confidence,
                    'osm_context' AS height_source,
                    FALSE AS is_historical,
                    'osm_context' AS prop_style,
                    COALESCE(CAST(name AS VARCHAR), '') AS hist_name,
                    '' AS hist_batch,
                    'osm_context' AS data_source,
                    ? AS data_year,
                    ? AS snapshot_date,
                    ST_Area_Spheroid(ST_FlipCoordinates(geom)) AS footprint_m2,
                    ST_XMin(geom) AS min_lon,
                    ST_YMin(geom) AS min_lat,
                    ST_XMax(geom) AS max_lon,
                    ST_YMax(geom) AS max_lat,
                    ST_MakeValid(geom) AS geom
                FROM ST_Read(?)
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                """,
                [data_year, snapshot_date, posix],
            )
            counts["buildings"] = _table_count(conn, "osm_context_buildings")
            _normalize_table_crs84(conn, "osm_context_buildings")
            _save_parquet(conn, "osm_context_buildings", pq_dir / "osm_context_buildings.parquet")
        else:
            counts["buildings"] = 0
            (pq_dir / "osm_context_buildings.parquet").unlink(missing_ok=True)

        # 2. Roads (preserve bridge/tunnel/layer for safe cross-source syntax bridging!)
        conn.execute("DROP TABLE IF EXISTS osm_context_roads")
        if r_cnt > 0:
            posix = str(r_tmp.resolve()).replace("\\", "/")
            lvl_cases = " ".join(
                f"WHEN LOWER(COALESCE(CAST(fclass AS VARCHAR), '')) = '{k}' THEN {v[0]}"
                for k, v in OSM_ROAD_LEVEL_MAP.items()
            )
            type_cases = " ".join(
                f"WHEN LOWER(COALESCE(CAST(fclass AS VARCHAR), '')) = '{k}' THEN '{v[1]}'"
                for k, v in OSM_ROAD_LEVEL_MAP.items()
            )
            conn.execute(
                f"""
                CREATE TABLE osm_context_roads AS
                SELECT
                    CAST(20000000 + row_number() OVER () AS INTEGER) AS road_id,
                    COALESCE(CAST(osm_id AS VARCHAR), '') AS osm_id,
                    COALESCE(NULLIF(TRIM(CAST(name AS VARCHAR)), ''), 'OSM周边道路') AS name,
                    COALESCE(CAST(fclass AS VARCHAR), 'residential') AS fclass,
                    CAST(CASE {lvl_cases} ELSE 3 END AS INTEGER) AS level,
                    CAST(CASE {type_cases} ELSE '一般道路' END AS VARCHAR) AS road_type,
                    COALESCE(CAST(bridge AS VARCHAR), 'F') AS bridge,
                    COALESCE(CAST(tunnel AS VARCHAR), 'F') AS tunnel,
                    COALESCE(TRY_CAST(layer AS INTEGER), 0) AS layer,
                    'osm_context' AS data_source,
                    ? AS data_year,
                    ? AS snapshot_date,
                    ST_Length_Spheroid(ST_FlipCoordinates(geom)) AS length_m,
                    ST_XMin(geom) AS min_lon,
                    ST_YMin(geom) AS min_lat,
                    ST_XMax(geom) AS max_lon,
                    ST_YMax(geom) AS max_lat,
                    ST_MakeValid(geom) AS geom
                FROM ST_Read(?)
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                """,
                [data_year, snapshot_date, posix],
            )
            counts["roads"] = _table_count(conn, "osm_context_roads")
            _normalize_table_crs84(conn, "osm_context_roads")
            _save_parquet(conn, "osm_context_roads", pq_dir / "osm_context_roads.parquet")
        else:
            counts["roads"] = 0
            (pq_dir / "osm_context_roads.parquet").unlink(missing_ok=True)

        # 3. Landuse
        conn.execute("DROP TABLE IF EXISTS osm_context_landuse")
        if lu_cnt > 0:
            posix = str(lu_tmp.resolve()).replace("\\", "/")
            lu_type_cases = " ".join(f"WHEN LOWER(CAST(fclass AS VARCHAR)) = '{k}' THEN '{v[0]}'" for k, v in OSM_LANDUSE_COLOR_MAP.items())
            lu_gb_cases = " ".join(f"WHEN LOWER(CAST(fclass AS VARCHAR)) = '{k}' THEN '{v[1]}'" for k, v in OSM_LANDUSE_COLOR_MAP.items())
            lu_col_cases = " ".join(f"WHEN LOWER(CAST(fclass AS VARCHAR)) = '{k}' THEN '{v[2]}'" for k, v in OSM_LANDUSE_COLOR_MAP.items())
            conn.execute(
                f"""
                CREATE TABLE osm_context_landuse AS
                SELECT
                    CAST(30000000 + row_number() OVER () AS INTEGER) AS lu_id,
                    0 AS class_code,
                    CAST(CASE {lu_type_cases} ELSE '其他用地' END AS VARCHAR) AS lu_type,
                    CAST(CASE {lu_gb_cases} ELSE 'E' END AS VARCHAR) AS gb_code,
                    CAST(CASE {lu_col_cases} ELSE '#e2e8f0' END AS VARCHAR) AS color,
                    'osm_context' AS data_source,
                    ? AS data_year,
                    ? AS snapshot_date,
                    ST_Area_Spheroid(ST_FlipCoordinates(geom)) AS area_m2,
                    ST_XMin(geom) AS min_lon,
                    ST_YMin(geom) AS min_lat,
                    ST_XMax(geom) AS max_lon,
                    ST_YMax(geom) AS max_lat,
                    ST_MakeValid(geom) AS geom
                FROM ST_Read(?)
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                """,
                [data_year, snapshot_date, posix],
            )
            counts["landuse"] = _table_count(conn, "osm_context_landuse")
            _normalize_table_crs84(conn, "osm_context_landuse")
            _save_parquet(conn, "osm_context_landuse", pq_dir / "osm_context_landuse.parquet")
        else:
            counts["landuse"] = 0
            (pq_dir / "osm_context_landuse.parquet").unlink(missing_ok=True)

        # 4. Water (polygon water_a)
        conn.execute("DROP TABLE IF EXISTS osm_context_water")
        if w_cnt > 0:
            posix = str(w_tmp.resolve()).replace("\\", "/")
            conn.execute(
                """
                CREATE TABLE osm_context_water AS
                SELECT
                    CAST(40000000 + row_number() OVER () AS INTEGER) AS water_id,
                    COALESCE(CAST(name AS VARCHAR), '') AS name,
                    COALESCE(CAST(fclass AS VARCHAR), 'water') AS fclass,
                    'osm_context' AS data_source,
                    ? AS data_year,
                    ? AS snapshot_date,
                    ST_XMin(geom) AS min_lon,
                    ST_YMin(geom) AS min_lat,
                    ST_XMax(geom) AS max_lon,
                    ST_YMax(geom) AS max_lat,
                    ST_MakeValid(geom) AS geom
                FROM ST_Read(?)
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                """,
                [data_year, snapshot_date, posix],
            )
            counts["water"] = _table_count(conn, "osm_context_water")
            _normalize_table_crs84(conn, "osm_context_water")
            _save_parquet(conn, "osm_context_water", pq_dir / "osm_context_water.parquet")
        else:
            counts["water"] = 0
            (pq_dir / "osm_context_water.parquet").unlink(missing_ok=True)

        # 5. Railways
        conn.execute("DROP TABLE IF EXISTS osm_context_rails")
        if rl_cnt > 0:
            posix = str(rl_tmp.resolve()).replace("\\", "/")
            conn.execute(
                """
                CREATE TABLE osm_context_rails AS
                SELECT
                    CAST(50000000 + row_number() OVER () AS INTEGER) AS rail_id,
                    COALESCE(CAST(name AS VARCHAR), '') AS name,
                    COALESCE(CAST(fclass AS VARCHAR), 'rail') AS fclass,
                    'osm_context' AS data_source,
                    ? AS data_year,
                    ? AS snapshot_date,
                    ST_XMin(geom) AS min_lon,
                    ST_YMin(geom) AS min_lat,
                    ST_XMax(geom) AS max_lon,
                    ST_YMax(geom) AS max_lat,
                    ST_MakeValid(geom) AS geom
                FROM ST_Read(?)
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                """,
                [data_year, snapshot_date, posix],
            )
            counts["rails"] = _table_count(conn, "osm_context_rails")
            _normalize_table_crs84(conn, "osm_context_rails")
            _save_parquet(conn, "osm_context_rails", pq_dir / "osm_context_rails.parquet")
        else:
            counts["rails"] = 0
            (pq_dir / "osm_context_rails.parquet").unlink(missing_ok=True)

    clean_states = {
        k: str(v).strip().lower()
        for k, v in (layer_states or {}).items()
        if k in FUSABLE_LAYERS and str(v).strip().lower() in VALID_COVERAGE_STATES
    }
    meta = {
        "mounted": True,
        "osm_dir": str(osm_path),
        "province_id": province_id,
        "region": region_name or province_id,
        "data_year": data_year,
        "snapshot_date": snapshot_date,
        "date_precision": {10: "day", 7: "month"}.get(len(snapshot_date), "year" if data_year else "unknown"),
        "buffer_m": buf_m,
        "dx_m": float(dx_m),
        "dy_m": float(dy_m),
        "mask_expand_m": max(0.0, min(15.0, float(mask_expand_m))),
        "layer_states": clean_states,
        "context_counts": counts,
        "attribution": "© OpenStreetMap contributors (ODbL 1.0)",
        "updated_at": time.time(),
    }
    _save_osm_context_meta(conn, meta)

    fused_counts = rebuild_materialized_fusion_tables(conn, pq_dir, meta=meta)
    meta["fused_counts"] = fused_counts
    _save_osm_context_meta(conn, meta)
    return meta


def rebuild_materialized_fusion_tables(
    conn: duckdb.DuckDBPyConnection,
    pq_dir: Path,
    meta: dict[str, Any] | None = None,
) -> dict[str, dict[str, int]]:
    """Materialize Domain 3 `fused_mvt_{layer}` tables via DuckDB Spatial cookie-cutter masking.

    Called once on OSM mount or after any user layer ingestion — never during MVT tile serving.
    """
    ctx_meta = meta if meta is not None else load_osm_context_meta(conn)
    if not ctx_meta or not ctx_meta.get("mounted"):
        for lyr in FUSABLE_LAYERS:
            conn.execute(f'DROP TABLE IF EXISTS "fused_mvt_{lyr}"')
        return {}

    try:
        conn.execute("SET geometry_always_xy = false")
    except Exception:
        pass

    mask_expand_m = float(ctx_meta.get("mask_expand_m", 0.0))
    layer_states = ctx_meta.get("layer_states") or {}
    snap_date = str(ctx_meta.get("data_year") or "").replace("'", "''")
    bbox = resolve_project_bbox(conn)
    ref_lat = 0.5 * (bbox[1] + bbox[3]) if bbox else 35.0
    fused_summary: dict[str, dict[str, int]] = {}

    for lyr in FUSABLE_LAYERS:
        ctx_tbl = f"osm_context_{lyr}"
        fused_tbl = f"fused_mvt_{lyr}"
        conn.execute(f'DROP TABLE IF EXISTS "{fused_tbl}"')

        user_cnt = _table_count(conn, lyr)
        ctx_cnt = _table_count(conn, ctx_tbl)
        if user_cnt == 0 and ctx_cnt == 0:
            (pq_dir / f"{fused_tbl}.parquet").unlink(missing_ok=True)
            fused_summary[lyr] = {"user": 0, "osm_context": 0, "status": _resolve_layer_coverage_status(conn, lyr, 0, layer_states)}
            continue

        if user_cnt > 0:
            _normalize_table_crs84(conn, lyr)
        if ctx_cnt > 0:
            _normalize_table_crs84(conn, ctx_tbl)
        status = _resolve_layer_coverage_status(conn, lyr, user_cnt, layer_states)
        has_mask = _build_mask_table(conn, lyr, status, mask_expand_m, ref_lat)

        user_sql = ""
        osm_sql = ""

        if lyr == "buildings":
            u_cols = _table_columns(conn, "buildings") if user_cnt > 0 else set()
            c_cols = _table_columns(conn, ctx_tbl) if ctx_cnt > 0 else set()
            if user_cnt > 0:
                he_u = "COALESCE(CAST(height_estimated AS BOOLEAN), FALSE)" if "height_estimated" in u_cols else "FALSE"
                fe_u = "COALESCE(CAST(floor_estimated AS BOOLEAN), FALSE)" if "floor_estimated" in u_cols else "FALSE"
                hm_u = "COALESCE(CAST(height_method AS VARCHAR), '')" if "height_method" in u_cols else "''"
                hc_u = "TRY_CAST(height_confidence AS DOUBLE)" if "height_confidence" in u_cols else "NULL::DOUBLE"
                hs_u = (
                    "COALESCE(NULLIF(CAST(height_source AS VARCHAR), ''), 'user')"
                    if "height_source" in u_cols
                    else "'user'"
                )
                dy_u = (
                    "COALESCE(NULLIF(CAST(data_year AS VARCHAR), ''), 'user')"
                    if "data_year" in u_cols
                    else "'user'"
                )
                user_sql = f"""
                SELECT
                    bldg_id,
                    CAST(floor AS DOUBLE) AS floor,
                    CAST(height_m AS DOUBLE) AS height_m,
                    is_historical, prop_style,
                    hist_name, hist_batch, footprint_m2,
                    min_lon, min_lat, max_lon, max_lat,
                    'user' AS data_source,
                    {dy_u} AS data_year,
                    {he_u} AS height_estimated,
                    {fe_u} AS floor_estimated,
                    {hm_u} AS height_method,
                    {hc_u} AS height_confidence,
                    {hs_u} AS height_source,
                    geom
                FROM buildings
                """
            if ctx_cnt > 0:
                he_c = "COALESCE(CAST(c.height_estimated AS BOOLEAN), TRUE)" if "height_estimated" in c_cols else "TRUE"
                fe_c = "COALESCE(CAST(c.floor_estimated AS BOOLEAN), TRUE)" if "floor_estimated" in c_cols else "TRUE"
                hm_c = "COALESCE(CAST(c.height_method AS VARCHAR), '')" if "height_method" in c_cols else "''"
                hc_c = "TRY_CAST(c.height_confidence AS DOUBLE)" if "height_confidence" in c_cols else "NULL::DOUBLE"
                hs_c = (
                    "COALESCE(NULLIF(CAST(c.height_source AS VARCHAR), ''), NULLIF(CAST(c.prop_style AS VARCHAR), ''), 'osm_context')"
                    if "height_source" in c_cols
                    else "COALESCE(NULLIF(CAST(c.prop_style AS VARCHAR), ''), 'osm_context')"
                )
                user_dedup_clause = (
                    """
                      AND NOT EXISTS (
                          SELECT 1 FROM buildings u
                          WHERE c.max_lon >= u.min_lon AND c.min_lon <= u.max_lon
                            AND c.max_lat >= u.min_lat AND c.min_lat <= u.max_lat
                            AND ST_Intersects(c.geom, u.geom)
                      )
                    """
                    if user_cnt > 0
                    else ""
                )
                if has_mask:
                    osm_sql = f"""
                    SELECT
                        c.bldg_id,
                        CAST(c.floor AS DOUBLE) AS floor,
                        CAST(c.height_m AS DOUBLE) AS height_m,
                        c.is_historical, c.prop_style,
                        c.hist_name, c.hist_batch, c.footprint_m2,
                        c.min_lon, c.min_lat, c.max_lon, c.max_lat,
                        'osm_context' AS data_source,
                        COALESCE(c.data_year, '{snap_date}') AS data_year,
                        {he_c} AS height_estimated,
                        {fe_c} AS floor_estimated,
                        {hm_c} AS height_method,
                        {hc_c} AS height_confidence,
                        {hs_c} AS height_source,
                        c.geom
                    FROM "{ctx_tbl}" c, _fusion_mask m
                    WHERE NOT ST_Intersects(c.geom, m.geom)
                      AND NOT ST_Within(ST_Centroid(c.geom), m.geom)
                      {user_dedup_clause}
                    """
                else:
                    where_clause = f"WHERE 1=1 {user_dedup_clause}" if user_dedup_clause else ""
                    osm_sql = f"""
                    SELECT
                        c.bldg_id,
                        CAST(c.floor AS DOUBLE) AS floor,
                        CAST(c.height_m AS DOUBLE) AS height_m,
                        c.is_historical, c.prop_style,
                        c.hist_name, c.hist_batch, c.footprint_m2,
                        c.min_lon, c.min_lat, c.max_lon, c.max_lat,
                        'osm_context' AS data_source,
                        COALESCE(c.data_year, '{snap_date}') AS data_year,
                        {he_c} AS height_estimated,
                        {fe_c} AS floor_estimated,
                        {hm_c} AS height_method,
                        {hc_c} AS height_confidence,
                        {hs_c} AS height_source,
                        c.geom
                    FROM "{ctx_tbl}" c
                    {where_clause}
                    """

        elif lyr == "landuse":
            if user_cnt > 0:
                user_sql = """
                SELECT
                    lu_id, class_code, lu_type, gb_code, color, area_m2,
                    min_lon, min_lat, max_lon, max_lat,
                    'user' AS data_source,
                    'user' AS data_year,
                    geom
                FROM landuse
                """
            if ctx_cnt > 0:
                if has_mask:
                    osm_sql = f"""
                    SELECT
                        lu_id, class_code, lu_type, gb_code, color,
                        ST_Area_Spheroid(ST_FlipCoordinates(diff_g)) AS area_m2,
                        ST_XMin(diff_g) AS min_lon, ST_YMin(diff_g) AS min_lat,
                        ST_XMax(diff_g) AS max_lon, ST_YMax(diff_g) AS max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        diff_g AS geom
                    FROM (
                        SELECT
                            c.lu_id, c.class_code, c.lu_type, c.gb_code, c.color, c.data_year,
                            CASE
                                WHEN ST_Intersects(c.geom, m.geom)
                                THEN ST_CollectionExtract(ST_Difference(ST_MakeValid(c.geom), m.geom), 3)
                                ELSE c.geom
                            END AS diff_g
                        FROM "{ctx_tbl}" c, _fusion_mask m
                    ) sub
                    WHERE diff_g IS NOT NULL AND NOT ST_IsEmpty(diff_g)
                      AND ST_Area_Spheroid(ST_FlipCoordinates(diff_g)) >= 1.0
                    """
                else:
                    osm_sql = f"""
                    SELECT
                        lu_id, class_code, lu_type, gb_code, color, area_m2,
                        min_lon, min_lat, max_lon, max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        geom
                    FROM "{ctx_tbl}"
                    """

        elif lyr == "water":
            if user_cnt > 0:
                user_sql = """
                SELECT
                    water_id, name, fclass, min_lon, min_lat, max_lon, max_lat,
                    'user' AS data_source,
                    'user' AS data_year,
                    geom
                FROM water
                """
            if ctx_cnt > 0:
                if has_mask:
                    osm_sql = f"""
                    SELECT
                        water_id, name, fclass,
                        ST_XMin(diff_g) AS min_lon, ST_YMin(diff_g) AS min_lat,
                        ST_XMax(diff_g) AS max_lon, ST_YMax(diff_g) AS max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        diff_g AS geom
                    FROM (
                        SELECT
                            c.water_id, c.name, c.fclass, c.data_year,
                            CASE
                                WHEN ST_Intersects(c.geom, m.geom)
                                THEN ST_CollectionExtract(ST_Difference(ST_MakeValid(c.geom), m.geom), 3)
                                ELSE c.geom
                            END AS diff_g
                        FROM "{ctx_tbl}" c, _fusion_mask m
                    ) sub
                    WHERE diff_g IS NOT NULL AND NOT ST_IsEmpty(diff_g)
                      AND ST_Area_Spheroid(ST_FlipCoordinates(diff_g)) >= 1.0
                    """
                else:
                    osm_sql = f"""
                    SELECT
                        water_id, name, fclass, min_lon, min_lat, max_lon, max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        geom
                    FROM "{ctx_tbl}"
                    """

        elif lyr == "roads":
            # CRITICAL: ST_Dump after ST_Difference explodes MULTILINESTRING into independent LINESTRINGs
            # so roads split across the redline NEVER act as one teleporting graph node!
            if user_cnt > 0:
                user_sql = """
                SELECT
                    road_id, osm_id, name, fclass, level, road_type,
                    'F' AS bridge, 'F' AS tunnel, 0 AS layer,
                    length_m, min_lon, min_lat, max_lon, max_lat,
                    'user' AS data_source,
                    'user' AS data_year,
                    geom
                FROM roads
                """
            if ctx_cnt > 0:
                if has_mask:
                    osm_sql = f"""
                    SELECT
                        CAST(20000000 + row_number() OVER () AS INTEGER) AS road_id,
                        osm_id, name, fclass, level, road_type,
                        bridge, tunnel, layer,
                        ST_Length_Spheroid(ST_FlipCoordinates(part_g)) AS length_m,
                        ST_XMin(part_g) AS min_lon, ST_YMin(part_g) AS min_lat,
                        ST_XMax(part_g) AS max_lon, ST_YMax(part_g) AS max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        part_g AS geom
                    FROM (
                        SELECT
                            osm_id, name, fclass, level, road_type, bridge, tunnel, layer, data_year,
                            UNNEST(ST_Dump(diff_g)).geom AS part_g
                        FROM (
                            SELECT
                                c.osm_id, c.name, c.fclass, c.level, c.road_type,
                                c.bridge, c.tunnel, c.layer, c.data_year,
                                CASE
                                    WHEN ST_Intersects(c.geom, m.geom)
                                    THEN ST_CollectionExtract(ST_Difference(ST_MakeValid(c.geom), m.geom), 2)
                                    ELSE ST_CollectionExtract(ST_MakeValid(c.geom), 2)
                                END AS diff_g
                            FROM "{ctx_tbl}" c, _fusion_mask m
                        ) d
                        WHERE diff_g IS NOT NULL AND NOT ST_IsEmpty(diff_g)
                    ) exploded
                    WHERE part_g IS NOT NULL AND NOT ST_IsEmpty(part_g)
                      AND ST_Length_Spheroid(ST_FlipCoordinates(part_g)) >= 1.0
                    """
                else:
                    osm_sql = f"""
                    SELECT
                        CAST(20000000 + row_number() OVER () AS INTEGER) AS road_id,
                        osm_id, name, fclass, level, road_type,
                        bridge, tunnel, layer,
                        ST_Length_Spheroid(ST_FlipCoordinates(part_g)) AS length_m,
                        ST_XMin(part_g) AS min_lon, ST_YMin(part_g) AS min_lat,
                        ST_XMax(part_g) AS max_lon, ST_YMax(part_g) AS max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        part_g AS geom
                    FROM (
                        SELECT
                            osm_id, name, fclass, level, road_type, bridge, tunnel, layer, data_year,
                            UNNEST(ST_Dump(ST_CollectionExtract(ST_MakeValid(geom), 2))).geom AS part_g
                        FROM "{ctx_tbl}"
                    ) exploded
                    WHERE part_g IS NOT NULL AND NOT ST_IsEmpty(part_g)
                      AND ST_Length_Spheroid(ST_FlipCoordinates(part_g)) >= 1.0
                    """

        elif lyr == "rails":
            if user_cnt > 0:
                user_sql = """
                SELECT
                    rail_id, name, fclass, min_lon, min_lat, max_lon, max_lat,
                    'user' AS data_source,
                    'user' AS data_year,
                    geom
                FROM rails
                """
            if ctx_cnt > 0:
                if has_mask:
                    osm_sql = f"""
                    SELECT
                        CAST(50000000 + row_number() OVER () AS INTEGER) AS rail_id,
                        name, fclass,
                        ST_XMin(part_g) AS min_lon, ST_YMin(part_g) AS min_lat,
                        ST_XMax(part_g) AS max_lon, ST_YMax(part_g) AS max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        part_g AS geom
                    FROM (
                        SELECT
                            name, fclass, data_year,
                            UNNEST(ST_Dump(diff_g)).geom AS part_g
                        FROM (
                            SELECT
                                c.name, c.fclass, c.data_year,
                                CASE
                                    WHEN ST_Intersects(c.geom, m.geom)
                                    THEN ST_CollectionExtract(ST_Difference(ST_MakeValid(c.geom), m.geom), 2)
                                    ELSE ST_CollectionExtract(ST_MakeValid(c.geom), 2)
                                END AS diff_g
                            FROM "{ctx_tbl}" c, _fusion_mask m
                        ) d
                        WHERE diff_g IS NOT NULL AND NOT ST_IsEmpty(diff_g)
                    ) exploded
                    WHERE part_g IS NOT NULL AND NOT ST_IsEmpty(part_g)
                      AND ST_Length_Spheroid(ST_FlipCoordinates(part_g)) >= 1.0
                    """
                else:
                    osm_sql = f"""
                    SELECT
                        rail_id, name, fclass, min_lon, min_lat, max_lon, max_lat,
                        'osm_context' AS data_source,
                        COALESCE(data_year, '{snap_date}') AS data_year,
                        geom
                    FROM "{ctx_tbl}"
                    """

        branches = [b for b in (user_sql.strip(), osm_sql.strip()) if b]
        if not branches:
            conn.execute("DROP TABLE IF EXISTS _fusion_mask")
            (pq_dir / f"{fused_tbl}.parquet").unlink(missing_ok=True)
            fused_summary[lyr] = {"user": 0, "osm_context": 0, "status": status}
            continue

        combined_sql = "\nUNION ALL\n".join(branches)
        # A building-only supplement may have a different date than the road package.
        layer_date = (ctx_meta.get("building_context_year") if lyr == "buildings" and
                      ctx_meta.get("building_context_source") else ctx_meta.get("snapshot_date"))
        conn.execute(
            f"""CREATE TABLE "{fused_tbl}" AS SELECT *,
                CASE WHEN data_source = 'osm_context' THEN ? ELSE '' END AS snapshot_date
                FROM ({combined_sql})""",
            [str(layer_date or "")],
        )

        conn.execute("DROP TABLE IF EXISTS _fusion_mask")
        _normalize_table_crs84(conn, fused_tbl)
        _save_parquet(conn, fused_tbl, pq_dir / f"{fused_tbl}.parquet")

        u_final = conn.execute(f"SELECT COUNT(*) FROM \"{fused_tbl}\" WHERE data_source = 'user'").fetchone()[0]
        c_final = conn.execute(f"SELECT COUNT(*) FROM \"{fused_tbl}\" WHERE data_source = 'osm_context'").fetchone()[0]
        fused_summary[lyr] = {"user": int(u_final), "osm_context": int(c_final), "status": status}

    return fused_summary


def translate_osm_context_in_place(
    conn: duckdb.DuckDBPyConnection,
    pq_dir: Path,
    delta_dx_m: float,
    delta_dy_m: float,
) -> None:
    """Shift already-mounted `osm_context_*` tables in-place via `ST_Affine` when `osm_dir` is unavailable."""
    bbox = resolve_project_bbox(conn)
    ref_lat = 0.5 * (bbox[1] + bbox[3]) if bbox else 35.0
    dx_deg, dy_deg = _meters_to_deg(delta_dx_m, ref_lat)
    if abs(dx_deg) < 1e-11 and abs(dy_deg) < 1e-11:
        return
    for lyr in FUSABLE_LAYERS:
        tbl = f"osm_context_{lyr}"
        if _table_count(conn, tbl) == 0:
            continue
        conn.execute(
            f"""
            CREATE OR REPLACE TABLE "{tbl}" AS
            SELECT * REPLACE (
                ST_SetCRS(ST_Affine(geom, 1.0, 0.0, 0.0, 1.0, ?, ?), 'OGC:CRS84') AS geom,
                min_lon + ? AS min_lon,
                max_lon + ? AS max_lon,
                min_lat + ? AS min_lat,
                max_lat + ? AS max_lat
            )
            FROM "{tbl}"
            """,
            [dx_deg, dy_deg, dx_deg, dx_deg, dy_deg, dy_deg],
        )
        _save_parquet(conn, tbl, pq_dir / f"{tbl}.parquet")


def mount_building_context_from_geojson(
    conn: duckdb.DuckDBPyConnection,
    pq_dir: Path,
    geojson_path: Path,
    *,
    source_label: str = "gba_2025",
    data_year: str = "",
    snapshot_date: str = "",
    region_name: str = "",
    attribution: str = "",
    buffer_m: float | None = None,
) -> dict[str, Any]:
    """Mount or enrich Domain 2 `osm_context_buildings` from real-height GeoJSON (GBA 2025 / 62-City / RS).

    Preserves any already-mounted `osm_context_{roads,landuse,water,rails}` layers and NEVER alters
    Domain 1 authoritative `buildings`. Re-materializes `fused_mvt_*` immediately so surrounding
    3D buildings upgrade from OSM flat estimates to real heights while Domain 1 stays 100% dominant.
    """
    from tempfile import TemporaryDirectory

    from src.core.building_schema import ESTIMATED_HEIGHT_METHODS, normalize_vector_file_for_duckdb

    src = Path(geojson_path)
    if not src.is_file():
        raise FileNotFoundError(f"建筑 GeoJSON 文件不存在：{src}")

    try:
        conn.execute("SET geometry_always_xy = false")
    except Exception:
        pass

    with TemporaryDirectory(prefix="ctx-bldg-norm-") as norm_tmp:
        clean_src = Path(norm_tmp) / "buildings_clean.geojson"
        norm_report = normalize_vector_file_for_duckdb(src, clean_src, layer="buildings")
        posix = str(clean_src.resolve()).replace("\\", "/")
        desc_rows = conn.execute("DESCRIBE SELECT * FROM ST_Read(?)", [posix]).fetchall()
        cols = {str(r[0]).lower(): str(r[0]) for r in desc_rows}
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        floor_col = cols.get("floor") or cols.get("levels")
        height_col = cols.get("height_m") or cols.get("height")
        est_col = cols.get("height_estimated")
        flr_est_col = cols.get("floor_estimated")
        method_col = cols.get("height_method")
        conf_col = cols.get("height_confidence")
        src_col = cols.get("height_source")
        year_col = cols.get("data_year")

        def _pos_finite_sql(col_name: str) -> str:
            c = f'TRY_CAST("{col_name}" AS DOUBLE)'
            return f"(CASE WHEN {c} IS NOT NULL AND NOT isnan({c}) AND NOT isinf({c}) AND {c} > 0.0 THEN {c} ELSE NULL END)"

        h_clean = _pos_finite_sql(height_col) if height_col else "NULL::DOUBLE"
        f_clean = _pos_finite_sql(floor_col) if floor_col else "NULL::DOUBLE"
        if height_col and floor_col:
            h_expr = f"GREATEST(2.5, LEAST(650.0, COALESCE({h_clean}, GREATEST(1.0, LEAST(180.0, COALESCE({f_clean}, 3.0))) * 3.2)))"
            f_expr = f"GREATEST(1.0, LEAST(180.0, COALESCE({f_clean}, ROUND(({h_expr}) / 3.2))))"
        elif height_col:
            h_expr = f"GREATEST(2.5, LEAST(650.0, COALESCE({h_clean}, 9.6)))"
            f_expr = f"GREATEST(1.0, LEAST(180.0, ROUND(({h_expr}) / 3.2)))"
        elif floor_col:
            f_expr = f"GREATEST(1.0, LEAST(180.0, COALESCE({f_clean}, 3.0)))"
            h_expr = f"({f_expr}) * 3.2"
        else:
            f_expr = "3.0"
            h_expr = "9.6"

        est_methods_sql = ", ".join(f"'{m}'" for m in sorted(ESTIMATED_HEIGHT_METHODS))
        method_raw = f'LOWER(TRIM(COALESCE(CAST("{method_col}" AS VARCHAR), \'\')))' if method_col else "''"
        raw_est_expr = f'TRY_CAST("{est_col}" AS BOOLEAN)' if est_col else "NULL::BOOLEAN"
        est_expr = (
            f"(COALESCE({raw_est_expr}, ({h_clean} IS NULL AND {f_clean} IS NULL)) "
            f"OR ({method_raw} IN ({est_methods_sql})) "
            f"OR ({h_clean} IS NULL AND {f_clean} IS NULL))"
        )
        raw_flr_est = f'TRY_CAST("{flr_est_col}" AS BOOLEAN)' if flr_est_col else "NULL::BOOLEAN"
        flr_est_expr = f"(COALESCE({raw_flr_est}, {f_clean} IS NULL) OR {est_expr} OR ({f_clean} IS NULL))"
        method_expr = (
            f"COALESCE(NULLIF(TRIM(CAST(\"{method_col}\" AS VARCHAR)), ''), CASE WHEN {est_expr} THEN 'default_fallback' ELSE 'context_height' END)"
            if method_col
            else f"(CASE WHEN {est_expr} THEN 'default_fallback' ELSE 'context_height' END)"
        )
        conf_expr = (
            f"CASE WHEN TRY_CAST(\"{conf_col}\" AS DOUBLE) IS NOT NULL AND NOT isnan(TRY_CAST(\"{conf_col}\" AS DOUBLE)) "
            f"THEN GREATEST(0.0, LEAST(1.0, TRY_CAST(\"{conf_col}\" AS DOUBLE))) ELSE NULL::DOUBLE END"
            if conf_col
            else "NULL::DOUBLE"
        )
        safe_style = str(source_label or "gba_2025").replace("'", "''")
        hsrc_expr = (
            f"COALESCE(NULLIF(TRIM(CAST(\"{src_col}\" AS VARCHAR)), ''), '{safe_style}')"
            if src_col
            else f"'{safe_style}'"
        )
        yr_expr = f'COALESCE(NULLIF(CAST("{year_col}" AS VARCHAR), \'\'), ?)' if year_col else "?"

        # Stage into temp table first: repair invalid polygons BEFORE computing spheroid area or replacing live tables
        conn.execute("DROP TABLE IF EXISTS _tmp_ctx_buildings_enrich")
        conn.execute(
            f"""
            CREATE TEMP TABLE _tmp_ctx_buildings_enrich AS
            SELECT
                CAST(10000000 + row_number() OVER () AS INTEGER) AS bldg_id,
                CAST(ROUND(CAST(floor_v AS DOUBLE), 1) AS DOUBLE) AS floor,
                CAST(ROUND(CAST(height_v AS DOUBLE), 2) AS DOUBLE) AS height_m,
                CAST(est_v AS BOOLEAN) AS height_estimated,
                CAST(flr_est_v AS BOOLEAN) AS floor_estimated,
                CAST(method_v AS VARCHAR) AS height_method,
                CAST(conf_v AS DOUBLE) AS height_confidence,
                CAST(hsrc_v AS VARCHAR) AS height_source,
                FALSE AS is_historical,
                '{safe_style}' AS prop_style,
                '' AS hist_name,
                '' AS hist_batch,
                'osm_context' AS data_source,
                yr_v AS data_year,
                ST_Area_Spheroid(ST_FlipCoordinates(valid_g)) AS footprint_m2,
                ST_XMin(valid_g) AS min_lon,
                ST_YMin(valid_g) AS min_lat,
                ST_XMax(valid_g) AS max_lon,
                ST_YMax(valid_g) AS max_lat,
                valid_g AS geom
            FROM (
                SELECT
                    {f_expr} AS floor_v,
                    {h_expr} AS height_v,
                    {est_expr} AS est_v,
                    {flr_est_expr} AS flr_est_v,
                    {method_expr} AS method_v,
                    {conf_expr} AS conf_v,
                    {hsrc_expr} AS hsrc_v,
                    {yr_expr} AS yr_v,
                    ST_CollectionExtract(ST_MakeValid("{geom_col}"), 3) AS valid_g
                FROM ST_Read(?)
                WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
            ) sub
            WHERE valid_g IS NOT NULL AND NOT ST_IsEmpty(valid_g)
            """,
            [snapshot_date or data_year, posix],
        )
    staged_cnt = _table_count(conn, "_tmp_ctx_buildings_enrich")
    if staged_cnt == 0:
        conn.execute("DROP TABLE IF EXISTS _tmp_ctx_buildings_enrich")
        raise ValueError("待融合的建筑 GeoJSON 未包含有效建筑多边形要素。")

    conn.execute("DROP TABLE IF EXISTS osm_context_buildings")
    conn.execute("CREATE TABLE osm_context_buildings AS SELECT * FROM _tmp_ctx_buildings_enrich")
    conn.execute("DROP TABLE IF EXISTS _tmp_ctx_buildings_enrich")
    _normalize_table_crs84(conn, "osm_context_buildings")
    _save_parquet(conn, "osm_context_buildings", pq_dir / "osm_context_buildings.parquet")

    existing = load_osm_context_meta(conn) or {}
    counts = dict(existing.get("context_counts") or {})
    counts["buildings"] = staged_cnt
    meta: dict[str, Any] = {
        "mounted": True,
        "osm_dir": existing.get("osm_dir", ""),
        "province_id": existing.get("province_id", ""),
        "region": existing.get("region") or region_name or source_label,
        "data_year": existing.get("data_year", data_year),
        "snapshot_date": existing.get("snapshot_date", snapshot_date),
        "buffer_m": float(existing.get("buffer_m")) if existing.get("buffer_m") is not None else float(buffer_m if buffer_m is not None else 1000.0),
        "dx_m": float(existing.get("dx_m", 0.0)),
        "dy_m": float(existing.get("dy_m", 0.0)),
        "mask_expand_m": float(existing.get("mask_expand_m", 0.0)),
        "layer_states": dict(existing.get("layer_states") or {}),
        "context_counts": counts,
        "attribution": existing.get("attribution") or attribution or source_label,
        "building_context_source": source_label,
        "building_context_year": snapshot_date or data_year,
        "building_context_attribution": attribution or source_label,
        "normalization_conflict_count": int(norm_report.get("conflict_count", 0)),
        "normalization_warnings": list(norm_report.get("warnings") or []),
        "updated_at": time.time(),
    }
    _save_osm_context_meta(conn, meta)

    fused_counts = rebuild_materialized_fusion_tables(conn, pq_dir, meta=meta)
    meta["fused_counts"] = fused_counts
    _save_osm_context_meta(conn, meta)
    return meta


def clear_osm_context_layers(conn: duckdb.DuckDBPyConnection, pq_dir: Path) -> None:
    """Remove all OSM context and materialized fusion tables + Parquet caches for the project."""
    for lyr in FUSABLE_LAYERS:
        conn.execute(f'DROP TABLE IF EXISTS "osm_context_{lyr}"')
        conn.execute(f'DROP TABLE IF EXISTS "fused_mvt_{lyr}"')
        for prefix in ("osm_context_", "fused_mvt_"):
            try:
                (pq_dir / f"{prefix}{lyr}.parquet").unlink(missing_ok=True)
            except OSError:
                pass
    _save_osm_context_meta(conn, None)
