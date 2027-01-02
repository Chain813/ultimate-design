"""UltimateDESIGN v7.0 Spatial Engine V2.

High-performance local spatial computation, multi-source vectorized fusion,
full-network rustworkx space syntax, dynamic MVT vector tile generation,
packed Float32 binary buffers, and multi-project ACID DuckDB workspace management.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import UTC, datetime
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import struct
import sys
import threading
import time
from typing import Any, Callable

import duckdb
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from src.config.site import geographic_center, geographic_extent
from src.config.site_templates import DEMO_PROJECT
from src.config.white_model import CONTEXT_PAD_RATIO as _CONTEXT_PAD_RATIO
from src.config.paths import (
    CSV_DIR,
    DATA_DIR,
    DATA_FILES,
    GIS_DIR,
    GIS_FILES,
    ROOT_DIR,
    STATIC_DIR,
    get_writable_projects_dir,
)
from src.core.runtime_adapter import (
    DEFAULT_PROJECT_ID,
    clear_all_caches,
    get_active_project_id,
    get_bound_project_id,
    runtime_state,
    set_active_project_id,
    set_state,
)

logger = logging.getLogger("ultimateDESIGN")

PROJECTS_ROOT = DATA_DIR / "projects"
REGISTRY_PATH = PROJECTS_ROOT / "registry.json"

SUPPORTED_MVT_LAYERS = {
    "buildings",
    "landuse",
    "roads",
    "rails",
    "water",
    "road_syntax_v2",
    "plots",
    "boundary",
}

SUPPORTED_BINARY_LAYERS = {"gvi", "poi", "traffic", "nlp"}

DEFAULT_AHP_WEIGHTS: dict[str, float] = {
    "far_gap": 0.25,
    "bldg_density": 0.20,
    "poi_vitality": 0.20,
    "green_quality": 0.20,
    "traffic_access": 0.15,
}

# Longitude conversion is always derived from the actual geometry latitude.
_LAT_M_PER_DEG = 111132.95


GB_LANDUSE_CATALOG: dict[str, dict[str, Any]] = {
    "R2": {"label": "二类居住用地 (R2)", "color": [250, 204, 21], "default_height": 24.0, "default_far": 2.1, "default_bcr": 0.28},
    "B1B2": {"label": "商业/商务混合 (B1/B2)", "color": [239, 68, 68], "default_height": 36.0, "default_far": 3.2, "default_bcr": 0.40},
    "B4": {"label": "文旅微更新混合 (B4/W)", "color": [245, 158, 11], "default_height": 18.0, "default_far": 1.6, "default_bcr": 0.35},
    "A3": {"label": "教育文化公服 (A2/A3)", "color": [139, 92, 246], "default_height": 21.0, "default_far": 1.8, "default_bcr": 0.32},
    "G1": {"label": "公园绿地/口袋广场 (G1)", "color": [16, 185, 129], "default_height": 4.5, "default_far": 0.15, "default_bcr": 0.08},
    "MIX": {"label": "商住综合更新单元 (R/B)", "color": [0, 113, 227], "default_height": 24.0, "default_far": 2.2, "default_bcr": 0.35},
}


def _metric_factors_for_lat(lat_deg: float) -> tuple[float, float, float]:
    """Return (lon_m_per_deg, lat_m_per_deg, deg2_to_m2) scaled by latitude cosine."""
    clamped_lat = max(-85.0, min(85.0, float(lat_deg)))
    lon_m = 111319.49 * max(0.05, math.cos(math.radians(clamped_lat)))
    lat_m = _LAT_M_PER_DEG
    return lon_m, lat_m, lon_m * lat_m


def _solar_spacing_coeff_for_lat(lat_deg: float) -> float:
    """Return GB 50180 Great Cold / Winter Solstice daylight spacing factor by latitude."""
    a = abs(float(lat_deg))
    if a < 25.0:
        return 1.0
    if a < 32.0:
        return 1.2
    if a < 40.0:
        return 1.5
    return 1.75

_POSITIVE_LEXICON = (
    "好", "赞", "喜欢", "震撼", "值得", "推荐", "漂亮", "历史", "文化", "浪漫",
    "收获", "方便", "热闹", "干净", "期待", "支持", "提升", "特色", "活力", "满意",
)
_NEGATIVE_LEXICON = (
    "差", "破", "旧", "乱", "堵", "脏", "臭", "贵", "坑", "失望",
    "不便", "闲置", "荒凉", "拥挤", "噪音", "危险", "缺乏", "不足",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _score_text_sentiment(text: str) -> float:
    """Fast deterministic sentiment scorer returning a float in [0.15, 0.95]."""
    if not text:
        return 0.62
    s = str(text)
    pos = sum(1 for w in _POSITIVE_LEXICON if w in s)
    neg = sum(1 for w in _NEGATIVE_LEXICON if w in s)
    raw = 0.62 + 0.08 * pos - 0.10 * neg
    return round(max(0.15, min(0.95, raw)), 4)


def _depthmapx_integration(step_dists: list[float], k: int) -> float:
    """Compute DepthMapX Hillier-Hanson RRA Integration with strict outlier guard."""
    if k < 3 or not step_dists:
        return 0.0
    md = float(sum(step_dists)) / float(k - 1)
    if md <= 1.0 + 1e-9:
        return 0.0
    ra = (2.0 * (md - 1.0)) / float(k - 2)
    if ra <= 1e-9:
        return 0.0
    d_k = (2.0 * (k * (math.log2((k + 2.0) / 3.0) - 1.0) + 1.0)) / float((k - 1) * (k - 2))
    if d_k <= 1e-9:
        return 0.0
    rra = ra / d_k
    if rra <= 1e-9:
        return 0.0
    integ = 1.0 / rra
    if not math.isfinite(integ) or integ <= 0.0 or integ >= 1000.0:
        return 0.0
    return round(float(integ), 4)


def _tile_to_wgs84_bbox(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """Convert XYZ slippy tile indices to WGS84 (min_lon, min_lat, max_lon, max_lat)."""
    n = float(1 << max(0, int(z)))
    min_lon = (float(x) / n) * 360.0 - 180.0
    max_lon = (float(x + 1) / n) * 360.0 - 180.0
    lat_rad_min = math.atan(math.sinh(math.pi * (1.0 - 2.0 * float(y + 1) / n)))
    lat_rad_max = math.atan(math.sinh(math.pi * (1.0 - 2.0 * float(y) / n)))
    min_lat = math.degrees(lat_rad_min)
    max_lat = math.degrees(lat_rad_max)
    return min_lon, min_lat, max_lon, max_lat


def _clip_syntax_rows(rows, computation, output, *, check_cancelled=None):
    """Split disjoint in-domain parts before graph construction. Never join across a hole.

    The original roads are read only. Keep the first part's ID, assign a unique
    segment ID to any extra part, and retain the source row ID for the DB join.
    A buffer can contribute context but not visible, exportable analysis lines.
    """
    from shapely import force_2d
    from shapely.geometry import mapping, shape
    from shapely.ops import linemerge
    from pyproj import Geod

    def lines(g):
        if g.is_empty:
            return
        if g.geom_type == "LineString":
            if g.length > 0:
                yield g
        elif g.geom_type in ("MultiLineString", "GeometryCollection"):
            for child in g.geoms:
                yield from lines(child)

    geod = Geod(ellps="WGS84")
    extra_id = max((int(row[0]) for row in rows), default=0) + 1
    clipped, original_ids, visible = [], {}, {}
    for idx, row in enumerate(rows):
        if check_cancelled and idx % 128 == 0:
            check_cancelled()
        original = force_2d(shape(json.loads(row[9])))
        inside = original if computation.covers(original) else original.intersection(computation)
        # Separate disconnected components, never invent a connector between them.
        line_parts = list(lines(inside))
        # GEOS can split an exactly coincident border street at every polygon vertex.
        # Rejoin touching parts only, never gaps or point-only boundary contacts.
        if len(line_parts) > 1:
            line_parts = list(lines(linemerge(line_parts)))
        for part_index, line in enumerate(line_parts):
            rid = int(row[0]) if not part_index else extra_id
            if part_index:
                extra_id += 1
            original_ids[rid] = int(row[0])
            clipped.append((rid, *row[1:4], geod.geometry_length(line), *line.bounds,
                            json.dumps(mapping(line)), *row[10:]))
            if computation is output or output.covers(line):
                visible[rid] = line
            else:
                parts = list(lines(line.intersection(output)))
                if parts:
                    visible[rid] = parts[0] if len(parts) == 1 else linemerge(parts)
    return clipped, original_ids, visible


def _extract_linestring_coords(geom_json: str) -> list[tuple[float, float]]:
    """Extract 2D coordinate sequence from a GeoJSON LineString or MultiLineString."""
    try:
        g = json.loads(geom_json)
    except Exception:
        return []
    gtype = g.get("type", "")
    coords = g.get("coordinates") or []
    pts: list[tuple[float, float]] = []
    if gtype == "LineString":
        for pt in coords:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                pts.append((float(pt[0]), float(pt[1])))
    elif gtype == "MultiLineString":
        for line in coords:
            if isinstance(line, (list, tuple)):
                for pt in line:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                        pts.append((float(pt[0]), float(pt[1])))
    return pts


def _check_massing_numbers(params):
    # Validate before creating a row: a rejected design must not leave a new parcel behind.
    for key in ("height_m", "effective_height_m", "target_far", "height_limit_m",
                "podium_height_m", "target_bcr", "tower_coverage_ratio", "setback_m",
                "floor_height_m", "target_green_ratio"):
        value = params.get(key)
        if value is None:
            continue
        try:
            valid = not isinstance(value, bool) and math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            valid = False
        if not valid:
            raise ValueError("控高、容积率、退距等参数必须是有效数字。")


class SpatialEngineV2:
    """DuckDB Spatial + GeoParquet + rustworkx + MVT engine with multi-project ACID isolation."""

    def __init__(self, projects_root: Path | None = None) -> None:
        self.projects_root = Path(projects_root) if projects_root else get_writable_projects_dir()
        self.registry_path = self.projects_root / "registry.json"
        self._lock = threading.RLock()
        self._project_locks: dict[str, threading.RLock] = {}
        self._connections: dict[str, duckdb.DuckDBPyConnection] = {}
        self._initialized_projects: set[str] = set()
        self._project_versions: dict[str, int] = {}
        self._mvt_cache: OrderedDict[tuple[str, int, str, int, int, int], bytes] = OrderedDict()
        self._mvt_cache_max = 2048
        self._mvt_bounds_use_extent: bool | None = None
        self._ensure_registry()

    # ═══════════════════════════════════════════════════════════════════
    # 1. Multi-Project ACID Workspace Management
    # ═══════════════════════════════════════════════════════════════════

    def _get_project_lock(self, project_id: str) -> threading.RLock:
        with self._lock:
            if project_id not in self._project_locks:
                self._project_locks[project_id] = threading.RLock()
            return self._project_locks[project_id]

    def _bump_version(self, project_id: str) -> int:
        with self._lock:
            v = self._project_versions.get(project_id, 0) + 1
            self._project_versions[project_id] = v
            return v

    def _default_project_entry(self) -> dict[str, Any]:
        now = _utc_now_iso()
        return {
            "project_id": DEFAULT_PROJECT_ID,
            **DEMO_PROJECT,
            "created_at": now,
            "updated_at": now,
        }

    def _ensure_registry(self) -> dict[str, Any]:
        with self._lock:
            self.projects_root.mkdir(parents=True, exist_ok=True)
            data: dict[str, Any] = {}
            needs_write = not self.registry_path.exists()
            if self.registry_path.exists():
                try:
                    data = json.loads(self.registry_path.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
                    needs_write = True

            if not isinstance(data, dict):
                data = {}
                needs_write = True

            projects = data.get("projects")
            if not isinstance(projects, dict):
                projects = {}
                needs_write = True

            if DEFAULT_PROJECT_ID not in projects:
                projects[DEFAULT_PROJECT_ID] = self._default_project_entry()
                needs_write = True

            active_id = str(data.get("active_project_id") or DEFAULT_PROJECT_ID).strip()
            if active_id not in projects:
                active_id = DEFAULT_PROJECT_ID
                needs_write = True

            reg = {
                "active_project_id": active_id,
                "projects": projects,
            }
            if needs_write:
                self._write_registry(reg)
            return reg

    def _write_registry(self, reg: dict[str, Any]) -> None:
        with self._lock:
            self.projects_root.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(reg, ensure_ascii=False, indent=2)
            for attempt in range(5):
                try:
                    self.registry_path.write_text(payload, encoding="utf-8")
                    return
                except PermissionError:
                    time.sleep(0.05 * (attempt + 1))
            try:
                self.registry_path.write_text(payload, encoding="utf-8")
            except Exception as exc:
                logger.debug("Registry write skipped due to concurrent lock: %s", exc)

    def _resolve_project_id(self, project_id: str | None = None) -> str:
        if project_id and str(project_id).strip():
            return str(project_id).strip()
        if bound := get_bound_project_id():
            return bound
        reg = self._ensure_registry()
        return str(reg.get("active_project_id") or DEFAULT_PROJECT_ID)

    def get_boundary_area_m2(self, project_id: str | None = None) -> float | None:
        pid = self._resolve_project_id(project_id)
        with self._get_project_lock(pid):
            self.ensure_project_initialized(pid)
            conn = self._get_connection(pid)
            row = self._fetch_one(
                conn, "SELECT ST_Area_Spheroid(ST_FlipCoordinates(ST_Union_Agg(geom))) FROM boundary"
            )
            return float(row[0]) if row and row[0] is not None else None

    def count_invalid_geometries(self, layer: str, project_id: str) -> int:
        if layer not in SUPPORTED_MVT_LAYERS:
            raise ValueError(f"Unknown spatial layer: {layer}")
        with self._get_project_lock(project_id):
            conn = self._get_connection(project_id)
            row = conn.execute(
                f'SELECT count(*) FROM "{layer}" WHERE geom IS NULL OR ST_IsEmpty(geom) '
                'OR NOT ST_IsValid(geom) OR ST_XMin(geom) < -180 OR ST_XMax(geom) > 180 '
                'OR ST_YMin(geom) < -90 OR ST_YMax(geom) > 90'
            ).fetchone()
            return int(row[0])

    def _project_dir(self, project_id: str) -> Path:
        pdir = self.projects_root / project_id
        pdir.mkdir(parents=True, exist_ok=True)
        pq_dir = pdir / "cache_geoparquet"
        pq_dir.mkdir(parents=True, exist_ok=True)
        (pdir / "raw").mkdir(parents=True, exist_ok=True)
        # If running with isolated UD_USER_DATA_DIR, seed pre-baked default GeoParquet cache once for instant offline boot
        if project_id == DEFAULT_PROJECT_ID and not any(pq_dir.glob("*.parquet")):
            bundled_pq = DATA_DIR / "projects" / DEFAULT_PROJECT_ID / "cache_geoparquet"
            if bundled_pq.exists() and bundled_pq.resolve() != pq_dir.resolve():
                for src_pq in bundled_pq.glob("*.parquet"):
                    try:
                        shutil.copy2(src_pq, pq_dir / src_pq.name)
                    except Exception:
                        pass
        return pdir

    def _duckdb_path(self, project_id: str) -> Path:
        return self._project_dir(project_id) / "workspace.duckdb"

    def _parquet_dir(self, project_id: str) -> Path:
        return self._project_dir(project_id) / "cache_geoparquet"

    @staticmethod
    def _extension_dir_candidates() -> list[Path]:
        """Ordered offline extension directories: env > bundled runtime > repo dev copy."""
        cands: list[Path] = []
        env_ext = os.environ.get("UD_DUCKDB_EXT_DIR", "").strip()
        if env_ext:
            cands.append(Path(env_ext))
        # Installed app: resources/runtime/python/python.exe -> resources/runtime/duckdb_extensions
        cands.append(Path(sys.executable).resolve().parent.parent / "duckdb_extensions")
        # Source checkout (dev mode): repo/desktop/electron/bundled/runtime/duckdb_extensions
        repo_root = Path(__file__).resolve().parents[2]
        cands.append(repo_root / "desktop" / "electron" / "bundled" / "runtime" / "duckdb_extensions")
        return cands

    def _load_spatial_extension(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Load DuckDB spatial extension with bundled offline extension priority (zero internet needed)."""
        for ext_dir in self._extension_dir_candidates():
            if not ext_dir.exists():
                continue
            posix_dir = str(ext_dir.resolve()).replace("\\", "/")
            try:
                conn.execute(f"SET extension_directory = '{posix_dir}';")
                conn.execute("LOAD spatial;")
                return
            except Exception:
                # Fallback: load exact .duckdb_extension binary path directly
                for ext_file in ext_dir.rglob("spatial.duckdb_extension"):
                    try:
                        posix_file = str(ext_file.resolve()).replace("\\", "/")
                        conn.execute(f"LOAD '{posix_file}';")
                        return
                    except Exception:
                        pass

        # Never let an online INSTALL write into a bundled/repo directory.
        try:
            conn.execute("RESET extension_directory;")
        except Exception:
            pass
        try:
            conn.execute("LOAD spatial;")
        except Exception:
            conn.execute("INSTALL spatial; LOAD spatial;")

    def _get_connection(self, project_id: str) -> duckdb.DuckDBPyConnection:
        with self._lock:
            conn = self._connections.get(project_id)
            if conn is not None:
                return conn
            db_path = self._duckdb_path(project_id)
            try:
                conn = duckdb.connect(str(db_path))
            except duckdb.IOException:
                logger.info(
                    "workspace.duckdb for '%s' is locked by another process; using in-memory DuckDB backed by GeoParquet cache.",
                    project_id,
                )
                conn = duckdb.connect(":memory:")
            self._load_spatial_extension(conn)
            try:
                conn.execute("SET geometry_always_xy = false")
            except duckdb.CatalogException:
                pass  # Spatial releases before DuckDB 2.0 use latitude-first spheroid functions.
            self._connections[project_id] = conn
            return conn

    def list_projects(self) -> list[dict[str, Any]]:
        """Return all registered projects with active status flag."""
        reg = self._ensure_registry()
        active_id = get_bound_project_id() or reg["active_project_id"]
        result: list[dict[str, Any]] = []
        for pid, meta in reg["projects"].items():
            item = dict(meta)
            item["project_id"] = pid
            item["is_active"] = pid == active_id
            result.append(item)
        result.sort(key=lambda x: (0 if x["project_id"] == DEFAULT_PROJECT_ID else 1, x.get("created_at", "")))
        return result

    def get_active_project(self) -> dict[str, Any]:
        """Return metadata for the currently active project."""
        reg = self._ensure_registry()
        active_id = get_bound_project_id() or reg["active_project_id"]
        meta = dict(reg["projects"].get(active_id) or {})
        meta["project_id"] = active_id
        meta["is_active"] = True
        return meta

    def get_active_project_id(self) -> str:
        """Return the project_id string of the currently active project."""
        return str(self.get_active_project().get("project_id") or DEFAULT_PROJECT_ID)

    def _project_clone_default(self, project_id: str) -> bool:
        reg = self._ensure_registry()
        meta = reg.get("projects", {}).get(project_id, {})
        if "clone_default" in meta:
            return bool(meta["clone_default"])
        return project_id == DEFAULT_PROJECT_ID

    def get_project_viewport(self, project_id: str | None = None) -> dict[str, Any]:
        """Compute active project bbox, center [lon, lat], and GB50180 daylight coefficient."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            # Never fit derived MVT/OSM context or infer a site from the project name.
            valid = """
                geom IS NOT NULL AND NOT ST_IsEmpty(geom) AND ST_IsValid(geom)
                AND ST_XMin(geom) >= -180 AND ST_XMax(geom) <= 180
                AND ST_YMin(geom) >= -90 AND ST_YMax(geom) <= 90
            """
            extent = "MIN(ST_XMin(geom)), MIN(ST_YMin(geom)), MAX(ST_XMax(geom)), MAX(ST_YMax(geom))"
            # Geometry, not the changing tile version, governs saved-camera validity.
            row = self._fetch_one(conn, f"""
                SELECT {extent}, md5(string_agg(sig, '' ORDER BY sig))
                FROM (SELECT geom, md5(ST_AsWKB(geom)) AS sig FROM boundary
                      WHERE {valid} AND ST_Dimension(geom)=2) AS shapes
            """)
            source, revision = "boundary", row[4]
            if row[0] is None:
                # Aggregate each table separately to tolerate differing geometry CRS tags.
                layers = ("plots", "buildings", "roads", "rails", "water", "landuse", "poi", "gvi", "traffic", "nlp")
                parts = [f'SELECT {extent} FROM "{layer}" WHERE {valid}'
                         for layer in layers if self._table_exists(conn, layer)]
                row = self._fetch_one(conn, """
                    SELECT MIN(w), MIN(s), MAX(e), MAX(n) FROM (
                """ + " UNION ALL ".join(parts) + ") AS shapes(w,s,e,n)") if parts else (None,) * 4
                source, revision = ("layers" if row[0] is not None else "empty"), None

            bounds = list(row[:4]) if row[0] is not None else None
            center = [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2] if bounds else None
            span = max(bounds[2]-bounds[0], bounds[3]-bounds[1], 0.005) if bounds else None
            # Never substitute a navigation point for study bounds, actual center or solar latitude.
            nav = {}
            if source == "empty":
                meta = self._ensure_registry()["projects"].get(proj_id, {})
                location = meta.get("location")
                if isinstance(location, dict):
                    nav = {"nav_center": location.get("nav_center"), "nav_zoom": location.get("nav_zoom")}
            return {
                "project_id": proj_id, "fit_source": source, "fit_revision": revision,
                "fit_bbox": bounds, "bbox": geographic_extent(bounds), "center": center,
                "longitude": center[0] if center else None, "latitude": center[1] if center else None,
                "zoom": round(max(1.0, min(16.2, 13.7 - math.log2(span / 0.032))), 2) if span else 1.0,
                "solar_coeff": _solar_spacing_coeff_for_lat(center[1]) if center else None,
                "project_version": int(self._project_versions.get(proj_id, 1)),
                **nav,
            }

    def sync_site_context(self, meta: dict[str, Any]) -> dict[str, Any]:
        """Keep direct engine switches, HTTP switches and boundary imports in sync."""
        pid = meta["project_id"]
        viewport = self.get_project_viewport(pid)
        if pid != get_active_project_id():
            return viewport
        if pid == DEFAULT_PROJECT_ID:
            runtime_state.pop("custom_site_context", None)
        else:
            context = {**meta, "viewport": viewport, "center": viewport.get("center"),
                       "bbox": viewport.get("bbox"), "project": {"name": meta.get("name", pid)}}
            area = self.get_boundary_area_m2(pid)
            if area is not None:
                context["area_ha"] = area / 10000.0
            runtime_state["custom_site_context"] = context
        return viewport

    def get_project_version(self, project_id: str | None = None) -> int:
        """Return monotonic revision counter for MVT cache busting."""
        proj_id = self._resolve_project_id(project_id)
        return int(self._project_versions.get(proj_id, 1))

    def get_osm_context_status(self, project_id: str | None = None) -> dict[str, Any]:
        """Return persisted B2+ OSM context metadata for the active project."""
        from src.core.osm_context_fusion import load_osm_context_meta

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            meta = load_osm_context_meta(conn)
            if not meta:
                return {"mounted": False, "project_id": proj_id, "project_version": self.get_project_version(proj_id)}
            return {**meta, "project_id": proj_id, "project_version": self.get_project_version(proj_id)}

    def mount_osm_context(
        self,
        osm_dir: str | Path,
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
        project_id: str | None = None,
        explicit_bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Mount a provincial OSM Shapefile directory as materialized 3D context around the project."""
        from src.core.osm_context_fusion import mount_osm_context_layers

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            pq_dir = self._parquet_dir(proj_id)
            meta = mount_osm_context_layers(
                conn,
                pq_dir,
                Path(osm_dir),
                buffer_m=buffer_m,
                dx_m=dx_m,
                dy_m=dy_m,
                mask_expand_m=mask_expand_m,
                layer_states=layer_states,
                data_year=data_year,
                snapshot_date=snapshot_date,
                province_id=province_id,
                region_name=region_name,
                explicit_bbox=explicit_bbox,
            )
            self._bump_version(proj_id)
            self._mvt_cache.clear()
            return {**meta, "project_id": proj_id, "project_version": self.get_project_version(proj_id)}

    def update_osm_context_settings(
        self,
        *,
        mask_expand_m: float | None = None,
        layer_states: dict[str, str] | None = None,
        dx_m: float | None = None,
        dy_m: float | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Re-materialize spatial cookie-cutter masks after transition-band or coverage-state edits."""
        from src.core.osm_context_fusion import (
            FUSABLE_LAYERS,
            VALID_COVERAGE_STATES,
            load_osm_context_meta,
            mount_osm_context_layers,
            rebuild_materialized_fusion_tables,
            translate_osm_context_in_place,
        )

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            pq_dir = self._parquet_dir(proj_id)
            meta = load_osm_context_meta(conn)
            if not meta or not meta.get("mounted"):
                raise ValueError("当前项目尚未挂载 OSM 周边语境底图。")

            prev_dx = float(meta.get("dx_m", 0.0))
            prev_dy = float(meta.get("dy_m", 0.0))
            next_dx = float(dx_m) if dx_m is not None else prev_dx
            next_dy = float(dy_m) if dy_m is not None else prev_dy
            next_expand = max(0.0, min(15.0, float(mask_expand_m))) if mask_expand_m is not None else float(meta.get("mask_expand_m", 0.0))
            next_states = dict(meta.get("layer_states") or {})
            if layer_states:
                for k, v in layer_states.items():
                    clean_v = str(v).strip().lower()
                    if k in FUSABLE_LAYERS and clean_v in VALID_COVERAGE_STATES:
                        next_states[k] = clean_v

            shift_changed = (abs(next_dx - prev_dx) > 1e-6) or (abs(next_dy - prev_dy) > 1e-6)
            if shift_changed and meta.get("osm_dir") and Path(str(meta["osm_dir"])).is_dir():
                updated = mount_osm_context_layers(
                    conn,
                    pq_dir,
                    Path(str(meta["osm_dir"])),
                    buffer_m=float(meta.get("buffer_m", 2000.0)),
                    dx_m=next_dx,
                    dy_m=next_dy,
                    mask_expand_m=next_expand,
                    layer_states=next_states,
                    data_year=str(meta.get("data_year", "")),
                    snapshot_date=str(meta.get("snapshot_date", "")),
                    province_id=str(meta.get("province_id", "")),
                    region_name=str(meta.get("region", "")),
                )
            else:
                if shift_changed:
                    translate_osm_context_in_place(conn, pq_dir, next_dx - prev_dx, next_dy - prev_dy)
                    meta["dx_m"] = next_dx
                    meta["dy_m"] = next_dy
                meta["mask_expand_m"] = next_expand
                meta["layer_states"] = next_states
                meta["updated_at"] = time.time()
                fused_counts = rebuild_materialized_fusion_tables(conn, pq_dir, meta=meta)
                meta["fused_counts"] = fused_counts
                conn.execute(
                    "INSERT OR REPLACE INTO stage_bus VALUES ('00', 'osm_context_meta', ?, ?)",
                    [json.dumps(meta, ensure_ascii=False), time.time()],
                )
                updated = meta

            self._bump_version(proj_id)
            self._mvt_cache.clear()
            return {**updated, "project_id": proj_id, "project_version": self.get_project_version(proj_id)}

    def get_project_bbox(self, project_id: str | None = None) -> tuple[float, float, float, float] | None:
        """Return WGS-84 bounding box of active project's boundary (or fallback user layers)."""
        from src.core.osm_context_fusion import resolve_project_bbox

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            return resolve_project_bbox(conn)

    def enrich_osm_context_buildings(
        self,
        geojson_path: str | Path,
        *,
        source_label: str = "gba_2025",
        data_year: str = "",
        snapshot_date: str = "",
        region_name: str = "",
        attribution: str = "",
        buffer_m: float | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Replace/upgrade Domain 2 `osm_context_buildings` with real-height GeoJSON and rebuild fused MVT."""
        from src.core.osm_context_fusion import mount_building_context_from_geojson

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            pq_dir = self._parquet_dir(proj_id)
            meta = mount_building_context_from_geojson(
                conn,
                pq_dir,
                Path(geojson_path),
                source_label=source_label,
                data_year=data_year,
                snapshot_date=snapshot_date,
                region_name=region_name,
                attribution=attribution,
                buffer_m=buffer_m,
            )
            self._bump_version(proj_id)
            self._mvt_cache.clear()
            return {**meta, "project_id": proj_id, "project_version": self.get_project_version(proj_id)}

    def clear_osm_context(self, project_id: str | None = None) -> dict[str, Any]:
        """Unmount OSM context layers while leaving all authoritative user layers untouched."""
        from src.core.osm_context_fusion import clear_osm_context_layers

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            clear_osm_context_layers(conn, self._parquet_dir(proj_id))
            self._bump_version(proj_id)
            self._mvt_cache.clear()
            return {"mounted": False, "project_id": proj_id, "project_version": self.get_project_version(proj_id)}

    def create_project(
        self,
        project_id: str,
        name: str,
        city: str = "自定义基地",
        clone_default: bool = False,
        description: str = "",
        bbox: list[float] | None = None,
        location: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Create a new isolated project workspace under data/projects/<project_id>/."""
        clean_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", (project_id or "").strip()).strip("_")
        if not clean_id:
            raise ValueError("Invalid project_id: must contain alphanumeric characters.")

        navigation = None
        if location is not None:
            from src.config.project_locations import project_location

            if clone_default or bbox is not None:
                raise ValueError("导航位置仅用于无研究范围的空白工程。")
            navigation = project_location(location)
            label = (city or "").strip()
            city = navigation.get("city") or (label if label != "自定义基地" else "") or navigation["province"]
        parsed_bbox = geographic_extent(bbox)
        if bbox is not None and not parsed_bbox:
            raise ValueError("工程范围须为有效的 [西经度, 南纬度, 东经度, 北纬度]。")

        with self._lock:
            reg = self._ensure_registry()
            if any(pid.casefold() == clean_id.casefold() for pid in reg["projects"]) or (self.projects_root / clean_id).exists():
                raise FileExistsError("工程编号已存在。")
            now = _utc_now_iso()
            entry: dict[str, Any] = {
                "project_id": clean_id,
                "name": (name or clean_id).strip(),
                "city": (city or "自定义基地").strip(),
                "created_at": now,
                "updated_at": now,
                "description": description or f"{city}独立规划工作区",
                "clone_default": bool(clone_default),
            }
            if navigation:
                entry["location"] = navigation
            if parsed_bbox:
                entry["bbox"] = parsed_bbox
            reg["projects"][clean_id] = entry
            self._write_registry(reg)
            self._project_dir(clean_id)

        if clone_default and clean_id != DEFAULT_PROJECT_ID:
            self.ensure_project_initialized(DEFAULT_PROJECT_ID)
            src_pq_dir = self._parquet_dir(DEFAULT_PROJECT_ID)
            dst_pq_dir = self._parquet_dir(clean_id)
            for pq_file in src_pq_dir.glob("*.parquet"):
                target_pq = dst_pq_dir / pq_file.name
                if not target_pq.exists():
                    shutil.copy2(pq_file, target_pq)

        self.ensure_project_initialized(clean_id)
        if not clone_default and parsed_bbox:
            self._seed_custom_bbox_workspace(clean_id, entry["name"], entry["city"], parsed_bbox)

        entry_out = dict(entry)
        entry_out["is_active"] = clean_id == reg["active_project_id"]
        return entry_out

    def _seed_custom_bbox_workspace(
        self,
        project_id: str,
        site_name: str,
        city_name: str,
        bbox: list[float],
    ) -> None:
        """Seed a clean 1-boundary + 2x2 starter editable plots from a student's custom city bbox."""
        min_lon, min_lat, max_lon, max_lat = [float(v) for v in bbox]
        if min_lon > max_lon:
            min_lon, max_lon = max_lon, min_lon
        if min_lat > max_lat:
            min_lat, max_lat = max_lat, min_lat
        plock = self._get_project_lock(project_id)
        with plock:
            conn = self._get_connection(project_id)
            pq_dir = self._parquet_dir(project_id)
            if self._table_count(conn, "plots") > 0:
                return

            conn.execute("DELETE FROM boundary").fetchall()
            conn.execute(
                """
                INSERT INTO boundary (id, name, area_m2, min_lon, min_lat, max_lon, max_lat, geom)
                SELECT 1, ?, ST_Area_Spheroid(ST_FlipCoordinates(g)), ?, ?, ?, ?, g
                FROM (SELECT ST_MakeEnvelope(?, ?, ?, ?) g)
                """,
                [f"{city_name}·{site_name}研究红线", min_lon, min_lat, max_lon, max_lat, min_lon, min_lat, max_lon, max_lat],
            ).fetchall()
            self._normalize_geom_crs(conn, "boundary")
            try:
                b_rev = conn.execute(
                    """
                    SELECT md5(string_agg(sig, '' ORDER BY sig))
                    FROM (SELECT md5(ST_AsWKB(geom)) AS sig FROM main.boundary)
                    """
                ).fetchone()[0]
                conn.execute(
                    "INSERT OR REPLACE INTO stage_bus VALUES ('00', 'layer_source_boundary', ?, ?)",
                    [
                        json.dumps(
                            {
                                "origin": "preset_seed",
                                "file": f"preset_bbox:{city_name}_{site_name}",
                                "city": city_name,
                                "site_name": site_name,
                                "count": 1,
                                "revision": b_rev,
                            },
                            ensure_ascii=False,
                        ),
                        time.time(),
                    ],
                ).fetchall()
            except Exception as exc:
                logger.debug("Preset seed boundary provenance stamp skipped: %s", exc)

            # Seed 2x2 editable starter planning plots inside the central 64% of the study boundary
            dlon = (max_lon - min_lon) * 0.32
            dlat = (max_lat - min_lat) * 0.32
            cx = (min_lon + max_lon) * 0.5
            cy = (min_lat + max_lat) * 0.5
            gap_lon = dlon * 0.14
            gap_lat = dlat * 0.14
            starter_cells = [
                (1, f"{site_name}-A1 商住混合单元", cx - dlon, cy + gap_lat * 0.5, cx - gap_lon * 0.5, cy + dlat, "MIX", 24.0, 2.2),
                (2, f"{site_name}-B1 商务文创单元", cx + gap_lon * 0.5, cy + gap_lat * 0.5, cx + dlon, cy + dlat, "B1B2", 36.0, 3.0),
                (3, f"{site_name}-R1 宜居社区单元", cx - dlon, cy - dlat, cx - gap_lon * 0.5, cy - gap_lat * 0.5, "R2", 18.0, 1.8),
                (4, f"{site_name}-G1 生态口袋公园", cx + gap_lon * 0.5, cy - dlat, cx + dlon, cy - gap_lat * 0.5, "G1", 6.0, 0.2),
            ]
            conn.execute("DELETE FROM plots").fetchall()
            for pid, pname, x0, y0, x1, y1, lu_code, h_m, far_val in starter_cells:
                conn.execute(
                    """
                    INSERT INTO plots (plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
                    SELECT ?, ?, ST_Area_Spheroid(ST_FlipCoordinates(g)), ?, ?, ?, ?, g
                    FROM (SELECT ST_MakeEnvelope(?, ?, ?, ?) g)
                    """,
                    [pid, pname, x0, y0, x1, y1, x0, y0, x1, y1],
                ).fetchall()
                lu_meta = GB_LANDUSE_CATALOG.get(lu_code, GB_LANDUSE_CATALOG["MIX"])
                conn.execute(
                    """
                    INSERT OR REPLACE INTO plot_massing_schemes (
                        plot_id, landuse_code, landuse_label, renewal_mode,
                        height_m, height_limit_m, podium_height_m, tower_coverage_ratio,
                        target_far, target_bcr, target_green_ratio, setback_m, floor_height_m, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        pid,
                        lu_code,
                        lu_meta["label"],
                        "微更新改造",
                        h_m,
                        round(max(24.0, h_m * 1.2), 1),
                        min(12.0, h_m),
                        0.65,
                        far_val,
                        lu_meta["default_bcr"],
                        0.28,
                        5.0,
                        3.6,
                        "学生课程基地初始可编辑控规地块",
                        time.time(),
                    ],
                ).fetchall()

            self._normalize_geom_crs(conn, "plots")
            for tbl_name, pq_name in (("boundary", "boundary.parquet"), ("plots", "plots.parquet")):
                try:
                    posix_pq = str((pq_dir / pq_name).resolve()).replace("\\", "/")
                    conn.execute(f'COPY (SELECT * FROM "{tbl_name}") TO \'{posix_pq}\' (FORMAT PARQUET)').fetchall()
                except Exception:
                    pass
            conn.execute("DROP TABLE IF EXISTS fused_plots").fetchall()
            self._bump_version(project_id)
            self._mvt_cache.clear()

    def switch_project(self, project_id: str) -> dict[str, Any]:
        """Switch active project, update runtime_adapter state, and invalidate MVT cache.

        NEVER touches data/rag_knowledge.json or data/gis/*.
        """
        clean_id = (project_id or "").strip()
        with self._lock:
            reg = self._ensure_registry()
            if clean_id not in reg["projects"]:
                raise ValueError(f"Project '{clean_id}' is not registered.")
            reg["active_project_id"] = clean_id
            reg["projects"][clean_id]["updated_at"] = _utc_now_iso()
            self._write_registry(reg)
            self._mvt_cache.clear()

        self.ensure_project_initialized(clean_id)
        set_active_project_id(clean_id, clear_cache=True)

        # Synchronize Streamlit mock/runtime session_state if present so project states stay isolated
        st_mod = sys.modules.get("streamlit")
        if st_mod is not None:
            st_state = getattr(st_mod, "session_state", None)
            if isinstance(st_state, dict):
                st_state.clear()

        # Restore persisted stage_bus from the project's DuckDB into runtime_state
        persisted_bus = self.load_stage_bus_flat(clean_id)
        set_state("stage_bus", persisted_bus)
        active = self.get_active_project()
        self.sync_site_context(active)
        return active

    def delete_project(self, project_id: str) -> bool:
        """Delete a non-default project workspace and remove it from registry.

        Raises ValueError if project_id == 'changchun_default'.
        NEVER touches data/rag_knowledge.json or data/gis/*.
        """
        clean_id = (project_id or "").strip()
        if clean_id == DEFAULT_PROJECT_ID:
            raise ValueError(f"Cannot delete default project '{DEFAULT_PROJECT_ID}'.")

        with self._lock:
            reg = self._ensure_registry()
            if clean_id not in reg["projects"]:
                return False

            conn = self._connections.pop(clean_id, None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

            self._initialized_projects.discard(clean_id)
            self._project_versions.pop(clean_id, None)
            del reg["projects"][clean_id]

            was_active = reg.get("active_project_id") == clean_id
            if was_active:
                reg["active_project_id"] = DEFAULT_PROJECT_ID
            self._write_registry(reg)
            self._mvt_cache.clear()

            pdir = self.projects_root / clean_id
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)

        if was_active:
            set_active_project_id(DEFAULT_PROJECT_ID, clear_cache=True)
        return True

    # ═══════════════════════════════════════════════════════════════════
    # 2. DuckDB Spatial Initialization & GeoParquet Caching
    # ═══════════════════════════════════════════════════════════════════

    def _fetch_one(
        self,
        conn: duckdb.DuckDBPyConnection,
        sql: str,
        params: list[Any] | None = None,
    ) -> tuple[Any, ...] | None:
        rows = conn.execute(sql, params or []).fetchall()
        return rows[0] if rows else None

    def _table_exists(self, conn: duckdb.DuckDBPyConnection, table_name: str) -> bool:
        row = self._fetch_one(
            conn,
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
            [table_name],
        )
        return bool(row and row[0] > 0)

    def _table_count(self, conn: duckdb.DuckDBPyConnection, table_name: str) -> int:
        if not self._table_exists(conn, table_name):
            return 0
        row = self._fetch_one(conn, f'SELECT COUNT(*) FROM "{table_name}"')
        return int(row[0]) if row else 0

    def _st_read_col_map(self, conn: duckdb.DuckDBPyConnection, file_path: Path) -> dict[str, str]:
        """Return lowercase -> actual column name map for ST_Read(file_path)."""
        posix_path = str(file_path.resolve()).replace("\\", "/")
        rows = conn.execute("DESCRIBE SELECT * FROM ST_Read(?)", [posix_path]).fetchall()
        return {str(r[0]).lower(): str(r[0]) for r in rows}

    def _normalize_geom_crs(self, conn: duckdb.DuckDBPyConnection, table_name: str) -> None:
        """Normalize any 'geom' column on table_name to uniform OGC:CRS84 CRS metadata ONLY if mismatched."""
        try:
            desc = conn.execute(f'DESCRIBE "{table_name}"').fetchall()
            geom_type = None
            for r in desc:
                if str(r[0]).lower() == "geom":
                    geom_type = str(r[1])
                    break
            if geom_type is not None and "OGC:CRS84" not in geom_type.upper():
                conn.execute(
                    f'CREATE OR REPLACE TABLE "{table_name}" AS '
                    f'SELECT * REPLACE (ST_SetCRS(geom, \'OGC:CRS84\') AS geom) FROM "{table_name}"'
                ).fetchall()
        except Exception:
            pass

    def _try_load_cached_table(
        self,
        conn: duckdb.DuckDBPyConnection,
        table_name: str,
        pq_path: Path,
    ) -> int:
        """Return row count > 0 if table already exists or can be loaded directly from GeoParquet cache."""
        if self._table_exists(conn, table_name):
            cnt = self._table_count(conn, table_name)
            if cnt > 0:
                self._normalize_geom_crs(conn, table_name)
                return cnt
            conn.execute(f'DROP TABLE IF EXISTS "{table_name}"').fetchall()

        posix_pq = str(pq_path.resolve()).replace("\\", "/")
        if pq_path.exists() and pq_path.stat().st_size > 128:
            try:
                conn.execute(
                    f'CREATE TABLE "{table_name}" AS SELECT * FROM read_parquet(?)',
                    [posix_pq],
                ).fetchall()
                self._normalize_geom_crs(conn, table_name)
                cnt = self._table_count(conn, table_name)
                if cnt > 0:
                    return cnt
                # An empty GeoParquet can describe geom as BLOB instead of GEOMETRY.
                # Let the loader recreate the typed empty schema.
                conn.execute(f'DROP TABLE IF EXISTS "{table_name}"').fetchall()
            except Exception:
                conn.execute(f'DROP TABLE IF EXISTS "{table_name}"').fetchall()
        return 0

    def _load_or_create_table_from_parquet(
        self,
        conn: duckdb.DuckDBPyConnection,
        table_name: str,
        pq_path: Path,
        create_sql: str,
        params: list[Any] | None = None,
    ) -> int:
        """Load table from GeoParquet cache if valid, else execute create_sql and export Parquet."""
        cached_cnt = self._try_load_cached_table(conn, table_name, pq_path)
        if cached_cnt > 0:
            return cached_cnt

        conn.execute(create_sql, params or []).fetchall()
        self._normalize_geom_crs(conn, table_name)
        cnt = self._table_count(conn, table_name)
        if cnt > 0:
            try:
                posix_pq = str(pq_path.resolve()).replace("\\", "/")
                pq_path.parent.mkdir(parents=True, exist_ok=True)
                conn.execute(
                    f'COPY (SELECT * FROM "{table_name}") TO \'{posix_pq}\' (FORMAT PARQUET)'
                ).fetchall()
            except Exception as exc:
                logger.debug("GeoParquet cache export skipped for %s: %s", table_name, exc)
        return cnt

    def _ingest_boundary(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        cached = self._try_load_cached_table(conn, "boundary", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        name_expr = f'COALESCE(CAST("{cols["name"]}" AS VARCHAR), \'研究范围红线\')' if "name" in cols else "'研究范围红线'"
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE boundary AS
        SELECT
            CAST(row_number() OVER () AS INTEGER) AS id,
            {name_expr} AS name,
            ST_Area_Spheroid(ST_FlipCoordinates("{geom_col}")) AS area_m2,
            ST_XMin("{geom_col}") AS min_lon,
            ST_YMin("{geom_col}") AS min_lat,
            ST_XMax("{geom_col}") AS max_lon,
            ST_YMax("{geom_col}") AS max_lat,
            "{geom_col}" AS geom
        FROM ST_Read(?)
        WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        """
        return self._load_or_create_table_from_parquet(conn, "boundary", pq_path, sql, [posix_src])

    def _ingest_plots(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        cached = self._try_load_cached_table(conn, "plots", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        id_expr = (
            f'COALESCE(TRY_CAST("{cols["objectid"]}" AS INTEGER), CAST(row_number() OVER () AS INTEGER))'
            if "objectid" in cols
            else "CAST(row_number() OVER () AS INTEGER)"
        )
        name_expr = (
            f'COALESCE(CAST("{cols["name"]}" AS VARCHAR), \'地块_\' || CAST(row_number() OVER () AS VARCHAR))'
            if "name" in cols
            else "'地块_' || CAST(row_number() OVER () AS VARCHAR)"
        )
        area_expr = f'ST_Area_Spheroid(ST_FlipCoordinates("{geom_col}"))'
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE plots AS
        SELECT
            {id_expr} AS plot_id,
            {name_expr} AS name,
            {area_expr} AS shape_area,
            ST_XMin("{geom_col}") AS min_lon,
            ST_YMin("{geom_col}") AS min_lat,
            ST_XMax("{geom_col}") AS max_lon,
            ST_YMax("{geom_col}") AS max_lat,
            "{geom_col}" AS geom
        FROM ST_Read(?)
        WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        """
        return self._load_or_create_table_from_parquet(conn, "plots", pq_path, sql, [posix_src])

    def _ingest_buildings(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        from src.core.building_schema import ESTIMATED_HEIGHT_METHODS, FLOOR_DERIVED_HEIGHT_METHODS

        cached = self._try_load_cached_table(conn, "buildings", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        floor_col = cols.get("floor") or cols.get("levels") or cols.get("building:levels")
        height_col = cols.get("height_m") or cols.get("height")
        est_col = cols.get("height_estimated")
        flr_est_col = cols.get("floor_estimated")
        method_col = cols.get("height_method")
        conf_col = cols.get("height_confidence")
        hsrc_col = cols.get("height_source") or cols.get("data_source")
        year_col = cols.get("data_year")

        def _pos_finite_sql(col_name: str) -> str:
            c = f'TRY_CAST("{col_name}" AS DOUBLE)'
            return f"(CASE WHEN {c} IS NOT NULL AND NOT isnan({c}) AND NOT isinf({c}) AND {c} > 0.0 THEN {c} ELSE NULL END)"

        f_clean = _pos_finite_sql(floor_col) if floor_col else "NULL::DOUBLE"
        h_clean = _pos_finite_sql(height_col) if height_col else "NULL::DOUBLE"

        if floor_col and height_col:
            floor_expr = f"GREATEST(1.0, LEAST(180.0, COALESCE({f_clean}, ROUND(COALESCE({h_clean}, 6.4) / 3.2))))"
            height_expr = f"GREATEST(2.5, LEAST(650.0, COALESCE({h_clean}, ({floor_expr}) * 3.2)))"
        elif height_col:
            height_expr = f"GREATEST(2.5, LEAST(650.0, COALESCE({h_clean}, 6.4)))"
            floor_expr = f"GREATEST(1.0, LEAST(180.0, ROUND(({height_expr}) / 3.2)))"
        elif floor_col:
            floor_expr = f"GREATEST(1.0, LEAST(180.0, COALESCE({f_clean}, 2.0)))"
            height_expr = f"({floor_expr}) * 3.2"
        else:
            floor_expr = "2.0"
            height_expr = "6.4"

        est_methods_sql = ", ".join(f"'{m}'" for m in sorted(ESTIMATED_HEIGHT_METHODS))
        flr_derived_sql = ", ".join(f"'{m}'" for m in sorted(FLOOR_DERIVED_HEIGHT_METHODS))
        method_raw = f'LOWER(TRIM(COALESCE(CAST("{method_col}" AS VARCHAR), \'\')))' if method_col else "''"
        raw_est_expr = f'TRY_CAST("{est_col}" AS BOOLEAN)' if est_col else "NULL::BOOLEAN"
        height_estimated_expr = (
            f"(COALESCE({raw_est_expr}, ({h_clean} IS NULL AND {f_clean} IS NULL)) "
            f"OR ({method_raw} IN ({est_methods_sql})) "
            f"OR ({h_clean} IS NULL AND {f_clean} IS NULL))"
        )
        raw_flr_est_expr = f'TRY_CAST("{flr_est_col}" AS BOOLEAN)' if flr_est_col else "NULL::BOOLEAN"
        floor_estimated_expr = (
            f"(COALESCE({raw_flr_est_expr}, ({f_clean} IS NULL)) "
            f"OR {height_estimated_expr} "
            f"OR ({f_clean} IS NULL))"
        )
        inferred_method_expr = (
            f"CASE WHEN {height_estimated_expr} THEN 'default_fallback' "
            f"WHEN {h_clean} IS NOT NULL AND {f_clean} IS NOT NULL THEN 'measured' "
            f"WHEN {h_clean} IS NOT NULL THEN 'user_height' "
            f"WHEN {f_clean} IS NOT NULL THEN 'user_floor' "
            f"ELSE 'default_fallback' END"
        )
        method_expr = (
            f'COALESCE(NULLIF(TRIM(CAST("{method_col}" AS VARCHAR)), \'\'), {inferred_method_expr})'
            if method_col
            else inferred_method_expr
        )
        conf_expr = (
            f'CASE WHEN TRY_CAST("{conf_col}" AS DOUBLE) IS NOT NULL AND NOT isnan(TRY_CAST("{conf_col}" AS DOUBLE)) '
            f'THEN GREATEST(0.0, LEAST(1.0, TRY_CAST("{conf_col}" AS DOUBLE))) ELSE NULL::DOUBLE END'
            if conf_col
            else "NULL::DOUBLE"
        )
        hsrc_expr = (
            f'COALESCE(NULLIF(TRIM(CAST("{hsrc_col}" AS VARCHAR)), \'\'), \'user\')'
            if hsrc_col
            else "'user'"
        )
        year_expr = (
            f'COALESCE(NULLIF(TRIM(CAST("{year_col}" AS VARCHAR)), \'\'), \'user\')'
            if year_col
            else "'user'"
        )

        # Keep render estimates separate from observed/measured evidence:
        # Never put fallback defaults or floor-multiplied heights into `source_height`,
        # and never put height-derived or fallback floors into `source_floor`.
        source_floor = (
            f"(CASE WHEN NOT ({height_estimated_expr}) AND NOT ({floor_estimated_expr}) THEN {f_clean} ELSE NULL::DOUBLE END)"
            if floor_col
            else "NULL::DOUBLE"
        )
        source_height = (
            f"(CASE WHEN NOT ({height_estimated_expr}) AND ({method_raw} NOT IN ({flr_derived_sql})) THEN {h_clean} ELSE NULL::DOUBLE END)"
            if height_col
            else "NULL::DOUBLE"
        )
        source_hist = f'TRY_CAST("{cols["is_historical"]}" AS BOOLEAN)' if "is_historical" in cols else "NULL::BOOLEAN"
        hist_expr = f'COALESCE(TRY_CAST("{cols["is_historical"]}" AS BOOLEAN), FALSE)' if "is_historical" in cols else "FALSE"
        style_expr = f'COALESCE(CAST("{cols["prop_style"]}" AS VARCHAR), \'normal\')' if "prop_style" in cols else "'normal'"
        hname_expr = f'COALESCE(CAST("{cols["hist_name"]}" AS VARCHAR), \'\')' if "hist_name" in cols else "''"
        hbatch_expr = f'COALESCE(CAST("{cols["hist_batch"]}" AS VARCHAR), \'\')' if "hist_batch" in cols else "''"
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE buildings AS
        SELECT
            CAST(row_number() OVER () AS INTEGER) AS bldg_id,
            CAST(floor_v AS DOUBLE) AS floor,
            CAST(height_v AS DOUBLE) AS height_m,
            CAST(hist_v AS BOOLEAN) AS is_historical,
            CAST(source_floor AS DOUBLE) AS source_floor,
            CAST(source_height AS DOUBLE) AS source_height,
            CAST(source_hist AS BOOLEAN) AS source_hist,
            CAST(height_est_v AS BOOLEAN) AS height_estimated,
            CAST(floor_est_v AS BOOLEAN) AS floor_estimated,
            CAST(method_v AS VARCHAR) AS height_method,
            CAST(conf_v AS DOUBLE) AS height_confidence,
            CAST(hsrc_v AS VARCHAR) AS height_source,
            CAST(year_v AS VARCHAR) AS data_year,
            style_v AS prop_style,
            hname_v AS hist_name,
            hbatch_v AS hist_batch,
            ST_Area_Spheroid(ST_FlipCoordinates(valid_g)) AS footprint_m2,
            ST_XMin(valid_g) AS min_lon,
            ST_YMin(valid_g) AS min_lat,
            ST_XMax(valid_g) AS max_lon,
            ST_YMax(valid_g) AS max_lat,
            valid_g AS geom
        FROM (
            SELECT
                {floor_expr} AS floor_v,
                {height_expr} AS height_v,
                {hist_expr} AS hist_v,
                {source_floor} AS source_floor,
                {source_height} AS source_height,
                {source_hist} AS source_hist,
                {height_estimated_expr} AS height_est_v,
                {floor_estimated_expr} AS floor_est_v,
                {method_expr} AS method_v,
                {conf_expr} AS conf_v,
                {hsrc_expr} AS hsrc_v,
                {year_expr} AS year_v,
                {style_expr} AS style_v,
                {hname_expr} AS hname_v,
                {hbatch_expr} AS hbatch_v,
                ST_CollectionExtract(ST_MakeValid("{geom_col}"), 3) AS valid_g
            FROM ST_Read(?)
            WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        ) sub
        WHERE valid_g IS NOT NULL AND NOT ST_IsEmpty(valid_g)
        """
        return self._load_or_create_table_from_parquet(conn, "buildings", pq_path, sql, [posix_src])

    def _ingest_landuse(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        cached = self._try_load_cached_table(conn, "landuse", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        cls_expr = f'COALESCE(TRY_CAST("{cols["class"]}" AS INTEGER), 0)' if "class" in cols else "0"
        type_col = cols.get("type") or cols.get("lu_type") or cols.get("landuse")
        type_expr = f'COALESCE(CAST("{type_col}" AS VARCHAR), \'居住用地\')' if type_col else "'居住用地'"
        gb_expr = f'COALESCE(CAST("{cols["gb_code"]}" AS VARCHAR), \'R\')' if "gb_code" in cols else "'R'"
        color_expr = f'COALESCE(CAST("{cols["color"]}" AS VARCHAR), \'#FFFF00\')' if "color" in cols else "'#FFFF00'"
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE landuse AS
        SELECT
            CAST(row_number() OVER () AS INTEGER) AS lu_id,
            {cls_expr} AS class_code,
            {type_expr} AS lu_type,
            {gb_expr} AS gb_code,
            {color_expr} AS color,
            ST_Area_Spheroid(ST_FlipCoordinates("{geom_col}")) AS area_m2,
            ST_XMin("{geom_col}") AS min_lon,
            ST_YMin("{geom_col}") AS min_lat,
            ST_XMax("{geom_col}") AS max_lon,
            ST_YMax("{geom_col}") AS max_lat,
            "{geom_col}" AS geom
        FROM ST_Read(?)
        WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        """
        return self._load_or_create_table_from_parquet(conn, "landuse", pq_path, sql, [posix_src])

    def _ingest_roads(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        cached = self._try_load_cached_table(conn, "roads", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        osm_expr = f'COALESCE(CAST("{cols["osm_id"]}" AS VARCHAR), \'\')' if "osm_id" in cols else "''"
        name_expr = f'COALESCE(NULLIF(TRIM(CAST("{cols["name"]}" AS VARCHAR)), \'\'), \'未命名道路\')' if "name" in cols else "'未命名道路'"
        fclass_expr = f'COALESCE(CAST("{cols["fclass"]}" AS VARCHAR), \'residential\')' if "fclass" in cols else "'residential'"
        lvl_expr = f'COALESCE(TRY_CAST("{cols["level"]}" AS INTEGER), 3)' if "level" in cols else "3"
        rtype_col = cols.get("type") or cols.get("road_type")
        rtype_expr = f'COALESCE(CAST("{rtype_col}" AS VARCHAR), \'三级道路\')' if rtype_col else "'三级道路'"
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE roads AS
        SELECT
            CAST(row_number() OVER () AS INTEGER) AS road_id,
            {osm_expr} AS osm_id,
            {name_expr} AS name,
            {fclass_expr} AS fclass,
            {lvl_expr} AS level,
            {rtype_expr} AS road_type,
            ST_Length_Spheroid(ST_FlipCoordinates("{geom_col}")) AS length_m,
            ST_XMin("{geom_col}") AS min_lon,
            ST_YMin("{geom_col}") AS min_lat,
            ST_XMax("{geom_col}") AS max_lon,
            ST_YMax("{geom_col}") AS max_lat,
            "{geom_col}" AS geom
        FROM ST_Read(?)
        WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        """
        return self._load_or_create_table_from_parquet(conn, "roads", pq_path, sql, [posix_src])

    def _ingest_rails(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        cached = self._try_load_cached_table(conn, "rails", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        osm_expr = f'COALESCE(CAST("{cols["osm_id"]}" AS VARCHAR), \'\')' if "osm_id" in cols else "''"
        name_expr = f'COALESCE(CAST("{cols["name"]}" AS VARCHAR), \'铁路线\')' if "name" in cols else "'铁路线'"
        fclass_expr = f'COALESCE(CAST("{cols["fclass"]}" AS VARCHAR), \'rail\')' if "fclass" in cols else "'rail'"
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE rails AS
        SELECT
            CAST(row_number() OVER () AS INTEGER) AS rail_id,
            {osm_expr} AS osm_id,
            {name_expr} AS name,
            {fclass_expr} AS fclass,
            ST_XMin("{geom_col}") AS min_lon,
            ST_YMin("{geom_col}") AS min_lat,
            ST_XMax("{geom_col}") AS max_lon,
            ST_YMax("{geom_col}") AS max_lat,
            "{geom_col}" AS geom
        FROM ST_Read(?)
        WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        """
        return self._load_or_create_table_from_parquet(conn, "rails", pq_path, sql, [posix_src])

    def _ingest_water(self, conn: duckdb.DuckDBPyConnection, src_path: Path, pq_path: Path) -> int:
        cached = self._try_load_cached_table(conn, "water", pq_path)
        if cached > 0:
            return cached
        if not src_path.exists():
            return 0
        cols = self._st_read_col_map(conn, src_path)
        geom_col = cols.get("geom") or cols.get("geometry") or "geom"
        name_expr = f'COALESCE(CAST("{cols["name"]}" AS VARCHAR), \'水系\')' if "name" in cols else "'水系'"
        fclass_expr = f'COALESCE(CAST("{cols["fclass"]}" AS VARCHAR), \'water\')' if "fclass" in cols else "'water'"
        posix_src = str(src_path.resolve()).replace("\\", "/")
        sql = f"""
        CREATE TABLE water AS
        SELECT
            CAST(row_number() OVER () AS INTEGER) AS water_id,
            {name_expr} AS name,
            {fclass_expr} AS fclass,
            ST_XMin("{geom_col}") AS min_lon,
            ST_YMin("{geom_col}") AS min_lat,
            ST_XMax("{geom_col}") AS max_lon,
            ST_YMax("{geom_col}") AS max_lat,
            "{geom_col}" AS geom
        FROM ST_Read(?)
        WHERE "{geom_col}" IS NOT NULL AND NOT ST_IsEmpty("{geom_col}")
        """
        return self._load_or_create_table_from_parquet(conn, "water", pq_path, sql, [posix_src])

    @staticmethod
    def _read_tabular_file(path: Path) -> pd.DataFrame:
        """Read .csv, .xlsx, or .xls into a DataFrame with stripped column headers."""
        suffix = path.suffix.lower()
        if suffix in {".xlsx", ".xls"}:
            engine_name = "openpyxl" if suffix == ".xlsx" else None
            df = pd.read_excel(path, engine=engine_name)
        else:
            last_exc: Exception | None = None
            df = None
            for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
                try:
                    df = pd.read_csv(path, encoding=enc)
                    break
                except UnicodeDecodeError as exc:
                    last_exc = exc
            if df is None:
                raise ValueError(f"无法解码表格文件（请另存为 UTF-8 CSV 或 Excel .xlsx）：{last_exc}")
        df.columns = [str(c).strip() for c in df.columns]
        return df

    @staticmethod
    def _pick_col(col_map: dict[str, str], aliases: tuple[str, ...]) -> str | None:
        for alias in aliases:
            key = alias.strip().lower()
            if key in col_map:
                return col_map[key]
        # Normalized fallback removing spaces / parentheses / units
        norm_map = {re.sub(r"[\s()（）_\-/]+", "", k): v for k, v in col_map.items()}
        for alias in aliases:
            nkey = re.sub(r"[\s()（）_\-/]+", "", alias.strip().lower())
            if nkey in norm_map:
                return norm_map[nkey]
        return None

    @staticmethod
    def _normalize_coord_system(coord_system: str | None) -> str:
        raw = str(coord_system or "wgs84").strip().lower().replace("-", "").replace("_", "")
        if raw in {"", "wgs84", "epsg4326", "4326", "gps"}:
            return "wgs84"
        if raw in {"gcj02", "gaode", "amap", "mars", "火星", "高德"}:
            return "gcj02"
        if raw in {"bd09", "baidu", "百度"}:
            return "bd09"
        raise ValueError(f"不支持的坐标系转换类型：{coord_system}（仅支持 wgs84 / gcj02 / bd09）。")

    @classmethod
    def _apply_coord_system_series(
        cls,
        lons: pd.Series,
        lats: pd.Series,
        coord_system: str | None,
    ) -> tuple[pd.Series, pd.Series]:
        cs = cls._normalize_coord_system(coord_system)
        if cs == "wgs84":
            return lons, lats
        from src.utils.geo_transform import bd09_to_wgs84, gcj02_to_wgs84_safe

        conv = gcj02_to_wgs84_safe if cs == "gcj02" else bd09_to_wgs84
        out_lon: list[float] = []
        out_lat: list[float] = []
        for x, y in zip(lons.tolist(), lats.tolist()):
            if pd.isna(x) or pd.isna(y):
                out_lon.append(np.nan)
                out_lat.append(np.nan)
            else:
                wx, wy = conv(float(x), float(y))
                out_lon.append(float(wx))
                out_lat.append(float(wy))
        return pd.Series(out_lon, index=lons.index, dtype=float), pd.Series(out_lat, index=lats.index, dtype=float)

    @staticmethod
    def _csv_lonlat(df, lon_col, lat_col, *, strict, optional=False):
        """Validate before any row filtering. Off-site WGS84 observations are legitimate."""
        lon = pd.to_numeric(df[lon_col], errors="coerce") if lon_col else pd.Series(np.nan, index=df.index)
        lat = pd.to_numeric(df[lat_col], errors="coerce") if lat_col else pd.Series(np.nan, index=df.index)
        if strict:
            valid = (lon.between(-180, 180) & lat.between(-90, 90)).fillna(False)
            if optional:
                valid |= ((df[lon_col].isna() if lon_col else True)
                          & (df[lat_col].isna() if lat_col else True))
            if not valid.all():
                first = int(np.flatnonzero(~valid)[0]) + 1
                raise ValueError(
                    f"第 {first} 条记录的经纬度有误（共 {int((~valid).sum())} 条）。"
                    "请使用 WGS84 经度 -180 到 180、纬度 -90 到 90；原图层未替换。"
                )
        return lon, lat

    _LON_ALIASES = ("lng", "lon", "longitude", "x", "经度", "东经", "经度(wgs84)", "经度_wgs84", "x坐标")
    _LAT_ALIASES = ("lat", "latitude", "y", "纬度", "北纬", "纬度(wgs84)", "纬度_wgs84", "y坐标")
    _NAME_ALIASES = ("name", "名称", "点位名", "点位名称", "设施名称", "站点名称", "poi名称", "标题")
    _CAT_ALIASES = ("type", "category", "类别", "分类", "设施类别", "类型", "大类", "业态")
    _ADDR_ALIASES = ("address", "地址", "详细地址", "位置")

    def _ingest_poi(
        self,
        conn: duckdb.DuckDBPyConnection,
        pq_path: Path,
        custom_csv: Path | None = None,
        coord_system: str | None = None,
    ) -> int:
        cached = self._try_load_cached_table(conn, "poi", pq_path)
        if cached > 0:
            return cached

        dfs: list[pd.DataFrame] = []
        paths = [custom_csv] if custom_csv else [DATA_FILES["poi"], DATA_FILES.get("poi_secondary")]
        for p in paths:
            if p and Path(p).exists():
                try:
                    dfs.append(self._read_tabular_file(Path(p)))
                except Exception:
                    if custom_csv is not None:
                        raise
        if not dfs:
            return 0

        df = pd.concat(dfs, ignore_index=True)
        col_map = {str(c).strip().lower(): c for c in df.columns}
        lon_col = self._pick_col(col_map, self._LON_ALIASES)
        lat_col = self._pick_col(col_map, self._LAT_ALIASES)
        name_col = self._pick_col(col_map, self._NAME_ALIASES)
        type_col = self._pick_col(col_map, self._CAT_ALIASES)
        addr_col = self._pick_col(col_map, self._ADDR_ALIASES)

        if not lon_col or not lat_col:
            if custom_csv is not None:
                raise ValueError("缺少经纬度字段，请使用 经度/X/lon/lng 和 纬度/Y/lat。")
            return 0
        lons, lats = self._csv_lonlat(df, lon_col, lat_col, strict=custom_csv is not None)
        lons, lats = self._apply_coord_system_series(lons, lats, coord_system)

        clean = pd.DataFrame({
            "name": df[name_col].fillna("POI点").astype(str) if name_col else "POI点",
            "category": df[type_col].fillna("综合服务").astype(str) if type_col else "综合服务",
            "address": df[addr_col].fillna("").astype(str) if addr_col else "",
            "lon": lons,
            "lat": lats,
        }).dropna(subset=["lon", "lat"])

        clean = clean.assign(
            lon_r=clean["lon"].round(4),
            lat_r=clean["lat"].round(4),
        ).drop_duplicates(subset=["lon_r", "lat_r", "name"]).drop(columns=["lon_r", "lat_r"]).reset_index(drop=True)
        clean["poi_id"] = np.arange(1, len(clean) + 1, dtype=np.int32)

        conn.register("_tmp_poi_df", clean)
        sql = """
        CREATE TABLE poi AS
        SELECT
            CAST(poi_id AS INTEGER) AS poi_id,
            CAST(name AS VARCHAR) AS name,
            CAST(category AS VARCHAR) AS category,
            CAST(address AS VARCHAR) AS address,
            CAST(lon AS DOUBLE) AS lon,
            CAST(lat AS DOUBLE) AS lat,
            ST_Point(CAST(lon AS DOUBLE), CAST(lat AS DOUBLE)) AS geom
        FROM _tmp_poi_df
        """
        cnt = self._load_or_create_table_from_parquet(conn, "poi", pq_path, sql)
        conn.unregister("_tmp_poi_df")
        return cnt

    def _ingest_traffic(
        self,
        conn: duckdb.DuckDBPyConnection,
        pq_path: Path,
        custom_csv: Path | None = None,
        coord_system: str | None = None,
    ) -> int:
        cached = self._try_load_cached_table(conn, "traffic", pq_path)
        if cached > 0:
            return cached

        src = custom_csv or Path(DATA_FILES["traffic"])
        if not src.exists():
            return 0
        df = self._read_tabular_file(src)
        col_map = {str(c).strip().lower(): c for c in df.columns}
        lon_col = self._pick_col(col_map, self._LON_ALIASES)
        lat_col = self._pick_col(col_map, self._LAT_ALIASES)
        name_col = self._pick_col(col_map, self._NAME_ALIASES)
        type_col = self._pick_col(col_map, self._CAT_ALIASES)
        vol_col = self._pick_col(col_map, ("volume", "flow", "流量", "交通量", "客流量", "车流量"))
        cong_col = self._pick_col(col_map, ("congestion", "拥堵", "拥堵指数", "拥堵度"))

        if not lon_col or not lat_col:
            if custom_csv is not None:
                raise ValueError("缺少经纬度字段，请使用 经度/X/lon/lng 和 纬度/Y/lat。")
            return 0
        lons, lats = self._csv_lonlat(df, lon_col, lat_col, strict=custom_csv is not None)
        lons, lats = self._apply_coord_system_series(lons, lats, coord_system)

        n = len(df)
        volume = pd.to_numeric(df[vol_col], errors="coerce") if vol_col else pd.Series(np.nan, index=df.index)
        congestion = pd.to_numeric(df[cong_col], errors="coerce") if cong_col else pd.Series(np.nan, index=df.index)
        clean = pd.DataFrame({
            "node_id": np.arange(1, n + 1, dtype=np.int32),
            "name": df[name_col].fillna("交通节点").astype(str) if name_col else "交通节点",
            "node_type": df[type_col].fillna("交通设施").astype(str) if type_col else "交通设施",
            "volume": volume.where(np.isfinite(volume) & (volume >= 0)),
            "congestion": congestion.where(congestion.between(0, 1)),
            "lon": lons,
            "lat": lats,
        }).dropna(subset=["lon", "lat"])

        conn.register("_tmp_traffic_df", clean)
        sql = """
        CREATE TABLE traffic AS
        SELECT
            CAST(node_id AS INTEGER) AS node_id,
            CAST(name AS VARCHAR) AS name,
            CAST(node_type AS VARCHAR) AS node_type,
            CAST(volume AS DOUBLE) AS volume,
            CAST(congestion AS DOUBLE) AS congestion,
            (volume IS NOT NULL AND congestion IS NOT NULL) AS source_pair,
            CAST(lon AS DOUBLE) AS lon,
            CAST(lat AS DOUBLE) AS lat,
            ST_Point(CAST(lon AS DOUBLE), CAST(lat AS DOUBLE)) AS geom
        FROM _tmp_traffic_df
        """
        cnt = self._load_or_create_table_from_parquet(conn, "traffic", pq_path, sql)
        conn.unregister("_tmp_traffic_df")
        return cnt

    def _ingest_gvi(
        self,
        conn: duckdb.DuckDBPyConnection,
        pq_path: Path,
        custom_csv: Path | None = None,
        coord_system: str | None = None,
    ) -> int:
        cached = self._try_load_cached_table(conn, "gvi", pq_path)
        if cached > 0:
            return cached

        gvi_path = custom_csv or Path(DATA_FILES["gvi"])
        pts_path = Path(DATA_FILES["points"])
        if not gvi_path.exists():
            return 0

        df_gvi = self._read_tabular_file(gvi_path)
        if "Folder" in df_gvi.columns and "ID" not in df_gvi.columns:
            df_gvi["ID"] = df_gvi["Folder"].astype(str).str.replace("Point_", "", regex=False)
            df_gvi["ID"] = pd.to_numeric(df_gvi["ID"], errors="coerce")

        col_map = {str(c).strip().lower(): c for c in df_gvi.columns}
        has_coords = bool(self._pick_col(col_map, self._LON_ALIASES) and self._pick_col(col_map, self._LAT_ALIASES))

        if custom_csv is None and not has_coords and pts_path.exists() and "ID" in df_gvi.columns:
            try:
                df_pts = pd.read_excel(pts_path)
                df = pd.merge(df_pts, df_gvi, on="ID", how="inner")
            except Exception:
                df = df_gvi
        else:
            df = df_gvi

        col_map = {str(c).strip().lower(): c for c in df.columns}
        lon_col = self._pick_col(col_map, self._LON_ALIASES)
        lat_col = self._pick_col(col_map, self._LAT_ALIASES)
        id_col = self._pick_col(col_map, ("id", "point_id", "点位编号", "编号", "序号"))
        # GVI is in percentage points even below 1. Only an explicit ratio column
        # changes that contract; infer neither a unit nor a score from the value.
        gvi_fields = [c for c in df.columns if str(c).strip().lower() in {"gvi", "gvi_pct", "gvi_ratio", "绿视率", "绿视率(%)"}]
        if len(gvi_fields) > 1:
            raise ValueError("请仅保留一个绿视率字段：GVI 或 GVI_pct（百分数），或 GVI_ratio（0–1 比例）。")
        gvi = pd.Series(np.nan, index=df.index)
        if gvi_fields:
            field = gvi_fields[0]
            gvi = pd.to_numeric(df[field], errors="coerce")
            if str(field).strip().lower() == "gvi_ratio":
                gvi = gvi * 100
            gvi = gvi.where(gvi.between(0, 100))
        svf_col = self._pick_col(col_map, ("svf", "天空开敞度", "天空视角"))
        enc_col = self._pick_col(col_map, ("enclosure", "围合度"))
        clu_col = self._pick_col(col_map, ("clutter", "杂乱度"))
        bvi_col = self._pick_col(col_map, ("building", "bvi", "建筑界面率"))

        n = len(df)
        if n == 0:
            return 0

        if lon_col and lat_col:
            lons, lats = self._csv_lonlat(df, lon_col, lat_col, strict=custom_csv is not None)
            lons, lats = self._apply_coord_system_series(lons, lats, coord_system)
        else:
            raise ValueError("缺少绿视率采样点经纬度，无法将数据定位到当前工程。")

        clean = pd.DataFrame({
            "point_id": pd.to_numeric(df[id_col], errors="coerce").fillna(pd.Series(range(1, n + 1))).astype(int)
            if id_col
            else np.arange(1, n + 1, dtype=np.int32),
            "gvi": gvi,
            "svf": pd.to_numeric(df[svf_col], errors="coerce") if svf_col else np.nan,
            "enclosure": pd.to_numeric(df[enc_col], errors="coerce") if enc_col else np.nan,
            "clutter": pd.to_numeric(df[clu_col], errors="coerce") if clu_col else np.nan,
            "bvi": pd.to_numeric(df[bvi_col], errors="coerce") if bvi_col else np.nan,
            "lon": lons,
            "lat": lats,
        }).dropna(subset=["lon", "lat"])

        conn.register("_tmp_gvi_df", clean)
        sql = """
        CREATE TABLE gvi AS
        SELECT
            CAST(point_id AS INTEGER) AS point_id,
            CAST(gvi AS DOUBLE) AS gvi,
            CAST(svf AS DOUBLE) AS svf,
            CAST(enclosure AS DOUBLE) AS enclosure,
            CAST(clutter AS DOUBLE) AS clutter,
            CAST(bvi AS DOUBLE) AS bvi,
            CAST(lon AS DOUBLE) AS lon,
            CAST(lat AS DOUBLE) AS lat,
            ST_Point(CAST(lon AS DOUBLE), CAST(lat AS DOUBLE)) AS geom
        FROM _tmp_gvi_df
        """
        cnt = self._load_or_create_table_from_parquet(conn, "gvi", pq_path, sql)
        conn.unregister("_tmp_gvi_df")
        return cnt

    def _ingest_nlp(
        self,
        conn: duckdb.DuckDBPyConnection,
        pq_path: Path,
        custom_csv: Path | None = None,
        coord_system: str | None = None,
    ) -> int:
        cached = self._try_load_cached_table(conn, "nlp", pq_path)
        if cached > 0:
            return cached

        src = custom_csv or Path(DATA_FILES["nlp"])
        if not src.exists():
            return 0

        df = self._read_tabular_file(src)
        n = len(df)
        if n == 0:
            return 0

        col_map = {str(c).strip().lower(): c for c in df.columns}
        text_col = self._pick_col(col_map, ("text", "评论", "内容", "评论内容", "文本", "留言"))
        kw_col = self._pick_col(col_map, ("keyword", "topic", "关键词", "主题", "标签"))
        src_col = self._pick_col(col_map, ("source", "来源", "平台"))
        score_col = self._pick_col(col_map, ("score", "sentiment", "情感分", "评分", "情感得分"))
        lon_col = self._pick_col(col_map, self._LON_ALIASES)
        lat_col = self._pick_col(col_map, self._LAT_ALIASES)

        texts = df[text_col].fillna("").astype(str).tolist() if text_col else [""] * n
        if score_col:
            values = pd.to_numeric(df[score_col], errors="coerce")
            sentiments = values.where(values.between(0, 1)).tolist()
        else:
            sentiments = [_score_text_sentiment(t) if t.strip() else np.nan for t in texts]

        # Unlocated documents can inform aggregate sentiment but must never create fake points.
        lons, lats = self._csv_lonlat(df, lon_col, lat_col, strict=custom_csv is not None, optional=True)
        lons, lats = self._apply_coord_system_series(lons, lats, coord_system)

        clean = pd.DataFrame({
            "doc_id": np.arange(1, n + 1, dtype=np.int32),
            "sentiment": sentiments,
            "score_origin": ["field" if score_col else "text_estimate" for _ in texts],
            "topic": df[kw_col].fillna("街区更新").astype(str) if kw_col else "街区更新",
            "source": df[src_col].fillna("公众舆情").astype(str) if src_col else "公众舆情",
            "text": texts,
            "lon": lons,
            "lat": lats,
        })

        conn.register("_tmp_nlp_df", clean)
        sql = """
        CREATE TABLE nlp AS
        SELECT
            CAST(doc_id AS INTEGER) AS doc_id,
            CAST(sentiment AS DOUBLE) AS sentiment,
            CASE WHEN sentiment IS NOT NULL THEN score_origin ELSE 'missing' END AS score_origin,
            CAST(topic AS VARCHAR) AS topic,
            CAST(source AS VARCHAR) AS source,
            CAST(text AS VARCHAR) AS text,
            CAST(lon AS DOUBLE) AS lon,
            CAST(lat AS DOUBLE) AS lat,
            ST_Point(CAST(lon AS DOUBLE), CAST(lat AS DOUBLE)) AS geom
        FROM _tmp_nlp_df
        """
        cnt = self._load_or_create_table_from_parquet(conn, "nlp", pq_path, sql)
        conn.unregister("_tmp_nlp_df")
        return cnt

    def _ensure_empty_schema(self, conn: duckdb.DuckDBPyConnection, pq_dir: Path) -> dict[str, int]:
        """Initialize clean zero-contamination tables when clone_default=False (loads project-local parquet if present)."""
        counts: dict[str, int] = {}
        empty_ddls: dict[str, str] = {
            "boundary": """
                CREATE TABLE IF NOT EXISTS boundary (
                    id INTEGER, name VARCHAR, area_m2 DOUBLE,
                    min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "plots": """
                CREATE TABLE IF NOT EXISTS plots (
                    plot_id INTEGER, name VARCHAR, shape_area DOUBLE,
                    min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "buildings": """
                CREATE TABLE IF NOT EXISTS buildings (
                    bldg_id INTEGER, floor DOUBLE, height_m DOUBLE, is_historical BOOLEAN,
                    prop_style VARCHAR, hist_name VARCHAR, hist_batch VARCHAR, footprint_m2 DOUBLE,
                    min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "landuse": """
                CREATE TABLE IF NOT EXISTS landuse (
                    lu_id INTEGER, class_code INTEGER, lu_type VARCHAR, gb_code VARCHAR, color VARCHAR,
                    area_m2 DOUBLE, min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "roads": """
                CREATE TABLE IF NOT EXISTS roads (
                    road_id INTEGER, osm_id VARCHAR, name VARCHAR, fclass VARCHAR, level INTEGER,
                    road_type VARCHAR, length_m DOUBLE,
                    min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "rails": """
                CREATE TABLE IF NOT EXISTS rails (
                    rail_id INTEGER, osm_id VARCHAR, name VARCHAR, fclass VARCHAR,
                    min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "water": """
                CREATE TABLE IF NOT EXISTS water (
                    water_id INTEGER, name VARCHAR, fclass VARCHAR,
                    min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
                    geom GEOMETRY
                )
            """,
            "poi": """
                CREATE TABLE IF NOT EXISTS poi (
                    poi_id INTEGER, name VARCHAR, category VARCHAR, address VARCHAR,
                    lon DOUBLE, lat DOUBLE, geom GEOMETRY
                )
            """,
            "traffic": """
                CREATE TABLE IF NOT EXISTS traffic (
                    node_id INTEGER, name VARCHAR, node_type VARCHAR, volume DOUBLE, congestion DOUBLE,
                    lon DOUBLE, lat DOUBLE, geom GEOMETRY
                )
            """,
            "gvi": """
                CREATE TABLE IF NOT EXISTS gvi (
                    point_id INTEGER, gvi DOUBLE, svf DOUBLE, enclosure DOUBLE, clutter DOUBLE, bvi DOUBLE,
                    lon DOUBLE, lat DOUBLE, geom GEOMETRY
                )
            """,
            "nlp": """
                CREATE TABLE IF NOT EXISTS nlp (
                    doc_id INTEGER, sentiment DOUBLE, topic VARCHAR, source VARCHAR, text VARCHAR,
                    lon DOUBLE, lat DOUBLE, geom GEOMETRY
                )
            """,
        }
        for tbl_name, ddl in empty_ddls.items():
            cnt = self._try_load_cached_table(conn, tbl_name, pq_dir / f"{tbl_name}.parquet")
            if cnt == 0 and not self._table_exists(conn, tbl_name):
                conn.execute(ddl).fetchall()
            counts[tbl_name] = self._table_count(conn, tbl_name)
        return counts

    def ensure_project_initialized(self, project_id: str | None = None) -> dict[str, Any]:
        """Ensure project's DuckDB spatial tables and GeoParquet cache are initialized."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            conn = self._get_connection(proj_id)
            pq_dir = self._parquet_dir(proj_id)

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stage_bus (
                    stage_code VARCHAR,
                    key VARCHAR,
                    payload_json VARCHAR,
                    updated_at DOUBLE,
                    PRIMARY KEY (stage_code, key)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS plot_massing_schemes (
                    plot_id INTEGER PRIMARY KEY,
                    landuse_code VARCHAR,
                    landuse_label VARCHAR,
                    renewal_mode VARCHAR,
                    height_m DOUBLE,
                    height_limit_m DOUBLE,
                    podium_height_m DOUBLE,
                    tower_coverage_ratio DOUBLE,
                    target_far DOUBLE,
                    target_bcr DOUBLE,
                    target_green_ratio DOUBLE,
                    setback_m DOUBLE,
                    floor_height_m DOUBLE,
                    notes VARCHAR,
                    updated_at DOUBLE
                )
                """
            )

            counts: dict[str, int] = {}
            if proj_id != DEFAULT_PROJECT_ID and not self._project_clone_default(proj_id):
                counts = self._ensure_empty_schema(conn, pq_dir)
            else:
                counts["boundary"] = self._ingest_boundary(conn, Path(GIS_FILES["boundary"]), pq_dir / "boundary.parquet")
                counts["plots"] = self._ingest_plots(conn, Path(GIS_FILES["plots"]), pq_dir / "plots.parquet")
                counts["buildings"] = self._ingest_buildings(conn, Path(GIS_FILES["buildings"]), pq_dir / "buildings.parquet")
                counts["landuse"] = self._ingest_landuse(conn, Path(GIS_FILES["landuse"]), pq_dir / "landuse.parquet")
                counts["roads"] = self._ingest_roads(conn, Path(GIS_FILES["roads"]), pq_dir / "roads.parquet")
                counts["rails"] = self._ingest_rails(conn, Path(GIS_FILES["rails"]), pq_dir / "rails.parquet")
                counts["water"] = self._ingest_water(conn, STATIC_DIR / "water.geojson", pq_dir / "water.parquet")
                counts["poi"] = self._ingest_poi(conn, pq_dir / "poi.parquet")
                counts["traffic"] = self._ingest_traffic(conn, pq_dir / "traffic.parquet")
                counts["gvi"] = self._ingest_gvi(conn, pq_dir / "gvi.parquet")
                counts["nlp"] = self._ingest_nlp(conn, pq_dir / "nlp.parquet")

            # Reload persisted OSM context & materialized fusion caches if previously mounted
            from src.core.osm_context_fusion import FUSABLE_LAYERS, load_osm_context_meta

            ctx_meta = load_osm_context_meta(conn)
            if ctx_meta and ctx_meta.get("mounted"):
                for lyr in FUSABLE_LAYERS:
                    for prefix in ("osm_context_", "fused_mvt_"):
                        tbl = f"{prefix}{lyr}"
                        if not self._table_exists(conn, tbl):
                            self._try_load_cached_table(conn, tbl, pq_dir / f"{tbl}.parquet")

            self._initialized_projects.add(proj_id)
            if proj_id not in self._project_versions:
                self._project_versions[proj_id] = 1

            return {
                "project_id": proj_id,
                "duckdb_path": str(self._duckdb_path(proj_id)),
                "parquet_cache_dir": str(pq_dir),
                "tables": counts,
            }

    # ═══════════════════════════════════════════════════════════════════
    # 3. Vectorized Multi-Source Spatial Fusion
    # ═══════════════════════════════════════════════════════════════════

    def get_plot_observations(self, project_id=None):
        """Aggregate measured points separately so POIs never multiply GVI samples."""
        pid = self._resolve_project_id(project_id)
        with self._get_project_lock(pid):
            tables = self.ensure_project_initialized(pid)["tables"]
            conn = self._get_connection(pid)
            from src.core.plot_observations import observations

            return observations(conn, tables, _metric_factors_for_lat)

    def get_diagnostic_plots(self, project_id=None):
        """Use the fused cache for presentation only. Never publish its proxy measurements."""
        pid = self._resolve_project_id(project_id)
        with self._get_project_lock(pid):
            display = {p["plot_id"]: p for p in self.build_fused_plots_table(pid)}
            version = self.get_project_version(pid)
            result = []
            db = self._get_connection(pid)
            drawn = dict(db.execute(
                "SELECT key, payload_json FROM stage_bus WHERE stage_code='00' AND starts_with(key,'drawn_plot:')"
            ).fetchall()) if self._table_exists(db, "stage_bus") else {}
            for obs in self.get_plot_observations(pid):
                row = display.get(obs["plot_id"], {})
                result.append({
                    **(row if row.get("name") == obs["name"] else {}), **obs,
                    "is_user_drawn": drawn.get(f"drawn_plot:{obs['plot_id']}") == json.dumps(obs["plot_shape_id"]),
                    "project_id": pid, "project_version": version,
                    "rank": None, "mpi_score": None, "priority": "待评估", "comparable": False,
                })
            return result

    def build_fused_plots_table(
        self,
        project_id: str | None = None,
        force_rebuild: bool = False,
    ) -> list[dict[str, Any]]:
        """Execute DuckDB Spatial SQL joins across plots, buildings, landuse, poi, gvi, nlp, traffic, and syntax."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)

            if not force_rebuild and self._table_exists(conn, "fused_plots") and self._table_count(conn, "fused_plots") > 0:
                df_cached = conn.execute("SELECT * FROM fused_plots ORDER BY plot_id").df()
                if not df_cached.empty:
                    records = df_cached.to_dict(orient="records")
                    return self._enrich_fused_with_massing(conn, records)

            # Ensure uniform CRS once before spatial join (0.05ms no-op if already OGC:CRS84)
            for _tbl in ("plots", "buildings", "landuse", "poi", "gvi", "nlp", "traffic", "road_syntax_v2"):
                if self._table_exists(conn, _tbl):
                    self._normalize_geom_crs(conn, _tbl)

            plot_rows = conn.execute(
                """
                SELECT
                    plot_id,
                    name,
                    COALESCE(NULLIF(shape_area, 0), ST_Area_Spheroid(ST_FlipCoordinates(geom))) AS area_m2,
                    min_lon, min_lat, max_lon, max_lat
                FROM plots
                ORDER BY plot_id
                """,
            ).fetchall()

            if not plot_rows:
                return []

            # Global fallback averages from point tables
            gvi_global = self._fetch_one(conn, "SELECT COALESCE(AVG(gvi), 15.5), COALESCE(AVG(svf), 36.0) FROM gvi")
            global_gvi_mean = float(gvi_global[0]) if (gvi_global and gvi_global[0] is not None) else 15.5
            global_svf_mean = float(gvi_global[1]) if (gvi_global and gvi_global[1] is not None) else 36.0

            nlp_global = self._fetch_one(conn, "SELECT COALESCE(AVG(sentiment), 0.65) FROM nlp")
            global_nlp_mean = float(nlp_global[0]) if (nlp_global and nlp_global[0] is not None) else 0.65

            tr_global = self._fetch_one(conn, "SELECT COALESCE(AVG(volume * (1.0 + congestion)), 650.0) FROM traffic")
            global_traffic_mean = float(tr_global[0]) if (tr_global and tr_global[0] is not None) else 650.0

            has_syntax = self._table_exists(conn, "road_syntax_v2") and self._table_count(conn, "road_syntax_v2") > 0
            global_syntax_mean = 1.25
            if has_syntax:
                syn_row = self._fetch_one(conn, "SELECT COALESCE(AVG(NULLIF(int_rn, 0)), 1.25) FROM road_syntax_v2")
                if syn_row and syn_row[0]:
                    global_syntax_mean = float(syn_row[0])

            now_ts = time.time()
            fused_records: list[dict[str, Any]] = []

            for pid, pname, area_m2, min_lon, min_lat, max_lon, max_lat in plot_rows:
                center_lon = round((float(min_lon) + float(max_lon)) * 0.5, 6)
                center_lat = round((float(min_lat) + float(max_lat)) * 0.5, 6)
                _, _, local_deg2_m2 = _metric_factors_for_lat(center_lat)
                area_m2 = float(area_m2)

                # Only intersecting buildings contribute to parcel statistics.
                b_row = conn.execute(
                    """
                    SELECT
                        COUNT(b.bldg_id) AS bldg_count,
                        COALESCE(SUM(ST_Area(ST_Intersection(p.geom, b.geom)) * ?), 0.0) AS fp_sum,
                        COALESCE(SUM(ST_Area(ST_Intersection(p.geom, b.geom)) * ? * b.floor), 0.0) AS gfa_sum,
                        COALESCE(AVG(b.floor), 0.0) AS avg_floor,
                        COALESCE(SUM(CASE WHEN b.is_historical THEN 1 ELSE 0 END), 0) AS hist_cnt
                    FROM plots p
                    JOIN buildings b
                      ON b.max_lon >= p.min_lon AND b.min_lon <= p.max_lon
                     AND b.max_lat >= p.min_lat AND b.min_lat <= p.max_lat
                     AND ST_Intersects(p.geom, b.geom)
                    WHERE p.plot_id = ?
                    """,
                    [local_deg2_m2, local_deg2_m2, pid],
                ).fetchall()[0]

                bldg_count = int(b_row[0]) if b_row else 0
                fp_sum = float(b_row[1]) if b_row else 0.0
                gfa_sum = float(b_row[2]) if b_row else 0.0
                avg_floor = float(b_row[3]) if b_row else 0.0
                hist_cnt = int(b_row[4]) if b_row else 0

                bcr = round(fp_sum / max(1.0, area_m2), 4)
                far = round(gfa_sum / max(1.0, area_m2), 4)
                avg_floor = round(avg_floor, 2)

                # 2. Dominant landuse join (safe when landuse table is empty in clean student projects)
                lu_rows = conn.execute(
                    """
                    SELECT l.lu_type, SUM(ST_Area(ST_Intersection(p.geom, l.geom))) AS overlap_area
                    FROM plots p
                    JOIN landuse l
                      ON l.max_lon >= p.min_lon - 0.001 AND l.min_lon <= p.max_lon + 0.001
                     AND l.max_lat >= p.min_lat - 0.001 AND l.min_lat <= p.max_lat + 0.001
                     AND ST_DWithin(p.geom, l.geom, 0.001)
                    WHERE p.plot_id = ?
                    GROUP BY l.lu_type
                    ORDER BY overlap_area DESC, COUNT(*) DESC
                    LIMIT 1
                    """,
                    [pid],
                ).fetchall()
                dominant_lu = str(lu_rows[0][0]) if (lu_rows and lu_rows[0][0]) else "综合更新混合"

                # 3. POI count & density (plot + walkable street frontage catchment)
                poi_cnt = 0
                for rad in (0.003, 0.006, 0.012):
                    p_row = conn.execute(
                        """
                        SELECT COUNT(*)
                        FROM plots p
                        JOIN poi
                          ON poi.lon BETWEEN p.min_lon - ? AND p.max_lon + ?
                         AND poi.lat BETWEEN p.min_lat - ? AND p.max_lat + ?
                         AND (ST_Intersects(p.geom, poi.geom) OR ST_DWithin(p.geom, poi.geom, ?))
                        WHERE p.plot_id = ?
                        """,
                        [rad, rad, rad, rad, rad, pid],
                    ).fetchall()[0]
                    poi_cnt = int(p_row[0]) if p_row else 0
                    if poi_cnt > 0:
                        break

                area_ha = area_m2 / 10000.0
                poi_density = round(poi_cnt / area_ha, 2) if area_ha > 0 else 0

                # 4. GVI & SVF street-view quality means
                gvi_val, svf_val = 0.0, 0.0
                for rad in (0.0035, 0.007, 0.015):
                    g_row = conn.execute(
                        """
                        SELECT COUNT(*), AVG(g.gvi), AVG(g.svf)
                        FROM plots p
                        JOIN gvi g
                          ON g.lon BETWEEN p.min_lon - ? AND p.max_lon + ?
                         AND g.lat BETWEEN p.min_lat - ? AND p.max_lat + ?
                         AND (ST_Intersects(p.geom, g.geom) OR ST_DWithin(p.geom, g.geom, ?))
                        WHERE p.plot_id = ?
                        """,
                        [rad, rad, rad, rad, rad, pid],
                    ).fetchall()[0]
                    if g_row and int(g_row[0]) > 0 and g_row[1] is not None:
                        gvi_val = float(g_row[1])
                        svf_val = float(g_row[2] or global_svf_mean)
                        break
                if gvi_val <= 0.0:
                    gvi_val = global_gvi_mean
                    svf_val = global_svf_mean

                # 5. NLP sentiment mean
                nlp_row = conn.execute(
                    """
                    SELECT COUNT(*), AVG(n.sentiment)
                    FROM plots p
                    JOIN nlp n
                      ON (ST_Intersects(p.geom, n.geom) OR ST_DWithin(p.geom, n.geom, 0.004))
                    WHERE p.plot_id = ?
                    """,
                    [pid],
                ).fetchall()[0]
                nlp_mean = float(nlp_row[1]) if (nlp_row and int(nlp_row[0]) > 0 and nlp_row[1] is not None) else global_nlp_mean

                # 6. Traffic load mean
                tr_row = conn.execute(
                    """
                    SELECT COUNT(*), AVG(t.volume * (1.0 + t.congestion))
                    FROM plots p
                    JOIN traffic t
                      ON ST_DWithin(p.geom, t.geom, 0.006)
                    WHERE p.plot_id = ?
                    """,
                    [pid],
                ).fetchall()[0]
                traffic_mean = float(tr_row[1]) if (tr_row and int(tr_row[0]) > 0 and tr_row[1] is not None) else global_traffic_mean

                # 7. Space syntax integration mean
                syntax_mean = global_syntax_mean
                if has_syntax:
                    syn_p = conn.execute(
                        """
                        SELECT COUNT(*), AVG(NULLIF(r.int_rn, 0))
                        FROM plots p
                        JOIN road_syntax_v2 r
                          ON ST_DWithin(p.geom, r.geom, 0.004)
                        WHERE p.plot_id = ?
                        """,
                        [pid],
                    ).fetchall()[0]
                    if syn_p and int(syn_p[0]) > 0 and syn_p[1] is not None:
                        syntax_mean = float(syn_p[1])

                fused_records.append({
                    "plot_id": int(pid),
                    "name": str(pname),
                    "area_m2": round(area_m2, 2),
                    "area_ha": round(area_m2 / 10000.0, 2),
                    "lon": center_lon,
                    "lat": center_lat,
                    "bldg_count": int(bldg_count),
                    "footprint_sum_m2": round(fp_sum, 2),
                    "gfa_sum_m2": round(gfa_sum, 2),
                    "bcr": bcr,
                    "far": far,
                    "avg_floor": avg_floor,
                    "existing_height_m": round(max(3.2, avg_floor * 3.2), 1),
                    "hist_bldg_count": int(hist_cnt),
                    "dominant_landuse": dominant_lu,
                    "poi_count": int(poi_cnt),
                    "poi_density": poi_density,
                    "gvi_mean": round(gvi_val, 2),
                    "svf_mean": round(svf_val, 2),
                    "nlp_sentiment_mean": round(nlp_mean, 4),
                    "syntax_int_mean": round(syntax_mean, 4),
                    "traffic_load_mean": round(traffic_mean, 2),
                    "updated_at": now_ts,
                })

            df_fused = pd.DataFrame(fused_records)
            conn.register("_tmp_fused_plots", df_fused)
            conn.execute("DROP TABLE IF EXISTS fused_plots")
            conn.execute("CREATE TABLE fused_plots AS SELECT * FROM _tmp_fused_plots")
            conn.unregister("_tmp_fused_plots")

            return self._enrich_fused_with_massing(conn, fused_records)

    def _enrich_fused_with_massing(
        self,
        conn: duckdb.DuckDBPyConnection,
        records: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Attach custom parametric massing, height control envelopes, and GB50180 daylight spacing."""
        if not records:
            return []

        schemes: dict[int, dict[str, Any]] = {}
        if self._table_exists(conn, "plot_massing_schemes"):
            rows = conn.execute(
                """
                SELECT
                    plot_id, landuse_code, landuse_label, renewal_mode,
                    height_m, height_limit_m, podium_height_m, tower_coverage_ratio,
                    target_far, target_bcr, target_green_ratio, setback_m, floor_height_m, notes
                FROM plot_massing_schemes
                """
            ).fetchall()
            for r in rows:
                schemes[int(r[0])] = {
                    "landuse_code": r[1],
                    "landuse_label": r[2],
                    "renewal_mode": r[3],
                    "height_m": r[4],
                    "height_limit_m": r[5],
                    "podium_height_m": r[6],
                    "tower_coverage_ratio": r[7],
                    "target_far": r[8],
                    "target_bcr": r[9],
                    "target_green_ratio": r[10],
                    "setback_m": r[11],
                    "floor_height_m": r[12],
                    "notes": r[13],
                }

        enriched: list[dict[str, Any]] = []
        for rec in records:
            item = dict(rec)
            pid = int(item.get("plot_id", 0))
            area_m2 = float(item["area_m2"])
            if area_m2 == 500.0:  # Old hand-drawn lots had a 500 m² floor, even in the cached table.
                real = self._fetch_one(conn, "SELECT ST_Area_Spheroid(ST_FlipCoordinates(geom)) "
                                       "FROM plots WHERE plot_id=?", [pid])
                if real and real[0] and real[0] > 0:
                    area_m2 = float(real[0])
                    item.update(area_m2=area_m2, area_ha=area_m2/10000)
            existing_h = float(item.get("existing_height_m") or max(3.2, float(item.get("avg_floor", 3.0)) * 3.2))
            item["existing_height_m"] = round(existing_h, 1)

            # Determine default center lat for solar spacing if lon/lat not stored on cached table
            if not geographic_center([item.get("lon"), item.get("lat")]):
                pbox = self._fetch_one(conn, "SELECT min_lon, min_lat, max_lon, max_lat FROM plots WHERE plot_id = ?", [pid])
                if pbox and pbox[0] is not None:
                    item["lon"] = round((float(pbox[0]) + float(pbox[2])) * 0.5, 6)
                    item["lat"] = round((float(pbox[1]) + float(pbox[3])) * 0.5, 6)
                else:
                    raise ValueError(f"地块 {pid} 缺少有效空间坐标。")
            lat_val = float(item["lat"])

            sch = schemes.get(pid)
            if sch and sch.get("height_m") is not None:
                custom_h = float(sch["height_m"])
                effective_h = custom_h
                h_limit = float(sch.get("height_limit_m") or max(24.0, round(custom_h * 1.2, 1)))
                podium_h = float(sch.get("podium_height_m") or min(12.0, effective_h))
                podium_h = max(3.0, min(effective_h, podium_h))
                tower_cov = float(sch.get("tower_coverage_ratio") or 0.65)
                setback_m = float(sch.get("setback_m") if sch.get("setback_m") is not None else 4.0)
                floor_h = float(sch.get("floor_height_m") or 3.6)
                planned_far = float(sch.get("target_far") or round(float(item.get("far", 1.4)), 2))
                planned_bcr = float(sch.get("target_bcr") or round(float(item.get("bcr", 0.32)), 3))
                planned_green = float(sch.get("target_green_ratio") if sch.get("target_green_ratio") is not None else 0.28)
                lu_code = str(sch.get("landuse_code") or "MIX")
                lu_label = str(sch.get("landuse_label") or GB_LANDUSE_CATALOG.get(lu_code, {}).get("label") or item.get("dominant_landuse", "综合更新单元"))
                renewal_mode = str(sch.get("renewal_mode") or "微更新改造")
            else:
                custom_h = None
                effective_h = existing_h
                h_limit = 24.0 if existing_h <= 20.0 else round(math.ceil(existing_h / 6.0) * 6.0 + 6.0, 1)
                podium_h = min(12.0, effective_h)
                tower_cov = 0.65
                setback_m = 4.0
                floor_h = 3.6
                planned_far = round(float(item.get("far", 1.4)), 2)
                planned_bcr = round(float(item.get("bcr", 0.32)), 3)
                planned_green = 0.28
                lu_code = "MIX"
                lu_label = str(item.get("dominant_landuse") or "混合更新用地")
                renewal_mode = "现状保留评估"

            solar_k = _solar_spacing_coeff_for_lat(lat_val)
            lu_rgb = GB_LANDUSE_CATALOG.get(lu_code, GB_LANDUSE_CATALOG["MIX"])["color"]
            item.update({
                "custom_height_m": round(custom_h, 1) if custom_h is not None else None,
                "effective_height_m": round(effective_h, 1),
                "height_limit_m": round(h_limit, 1),
                "podium_height_m": round(podium_h, 1),
                "tower_coverage_ratio": round(tower_cov, 2),
                "setback_m": round(setback_m, 1),
                "floor_height_m": round(floor_h, 2),
                "planned_far": round(planned_far, 2),
                "planned_bcr": round(planned_bcr, 3),
                "planned_green_ratio": round(planned_green, 3),
                "planned_gfa_m2": round(area_m2 * planned_far, 1),
                "estimated_floors": max(1, int(round(effective_h / max(2.8, floor_h)))),
                "landuse_code": lu_code,
                "landuse_label": lu_label,
                "landuse_color": lu_rgb,
                "renewal_mode": renewal_mode,
                "height_exceeded": bool(effective_h > h_limit + 0.05),
                "solar_spacing_coeff": solar_k,
                "solar_spacing_m": round(effective_h * solar_k, 1),
            })
            enriched.append(item)
        return enriched

    def get_fused_plots_geojson(self, project_id: str | None = None, *, _snapshot=None) -> dict[str, Any]:
        """Geometry and current measurements; reading a layer never runs or invents MPI."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            view = self.get_diagnostic_plots(proj_id) if _snapshot is None else _snapshot
            fused_by_id = {int(p["plot_id"]): p for p in view if p["project_id"] == proj_id}

            rows = conn.execute(
                """
                SELECT
                    p.plot_id,
                    p.name,
                    COALESCE(NULLIF(p.shape_area, 0), ST_Area_Spheroid(ST_FlipCoordinates(p.geom))) AS area_m2,
                    ST_AsGeoJSON(p.geom) AS geom_json,
                    (p.min_lon + p.max_lon) / 2, (p.min_lat + p.max_lat) / 2
                FROM plots p
                ORDER BY p.plot_id
                """,
            ).fetchall()

            features: list[dict[str, Any]] = []
            for r in rows:
                pid = int(r[0])
                f = fused_by_id.get(pid)
                if not f or f["name"] != r[1]:
                    continue
                area_m2 = float(f["area_m2"])
                props = {
                    "plot_id": pid,
                    "OBJECTID": pid,
                    "name": f.get("name") or r[1],
                    "area_m2": area_m2,
                    "Shape_Area": area_m2,
                    "area_ha": round(area_m2 / 10000.0, 2),
                    "lon": float(f.get("lon", r[4])),
                    "lat": float(f.get("lat", r[5])),
                    **f,
                    "custom_height_m": f.get("custom_height_m"),
                    "effective_height_m": float(f.get("effective_height_m", 9.6)),
                    "height_limit_m": float(f.get("height_limit_m", 24.0)),
                    "podium_height_m": float(f.get("podium_height_m", 9.6)),
                    "tower_coverage_ratio": float(f.get("tower_coverage_ratio", 0.65)),
                    "setback_m": float(f.get("setback_m", 4.0)),
                    "floor_height_m": float(f.get("floor_height_m", 3.6)),
                    "planned_far": f.get("planned_far"),
                    "planned_bcr": f.get("planned_bcr"),
                    "planned_green_ratio": float(f.get("planned_green_ratio", 0.28)),
                    "planned_gfa_m2": float(f.get("planned_gfa_m2", area_m2 * 1.4)),
                    "estimated_floors": int(f.get("estimated_floors", 3)),
                    "landuse_code": str(f.get("landuse_code", "MIX")),
                    "landuse_label": str(f.get("landuse_label", "混合更新用地")),
                    "landuse_color": f.get("landuse_color", [0, 113, 227]),
                    "renewal_mode": str(f.get("renewal_mode", "现状保留评估")),
                    "height_exceeded": bool(f.get("height_exceeded", False)),
                    "solar_spacing_m": float(f.get("solar_spacing_m", 16.0)),
                }
                features.append({
                    "type": "Feature",
                    "id": pid,
                    "properties": props,
                    "geometry": json.loads(r[3]) if r[3] else None,
                })

            return {
                "type": "FeatureCollection",
                "features": features,
            }

    # ═══════════════════════════════════════════════════════════════════
    # 3B. Parametric Massing, Custom Plot Height & Interactive Plot Drawing
    # ═══════════════════════════════════════════════════════════════════

    def upsert_plot_massing(
        self,
        plot_id: int | str,
        params: dict[str, Any],
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Upsert parametric plot height & regulatory metrics using height_driven or far_driven coupling."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            plots_list = self.build_fused_plots_table(proj_id)
            target = next((p for p in plots_list if str(p.get("plot_id")) == str(plot_id)), None)
            if not target:
                raise ValueError(f"Plot '{plot_id}' not found in project '{proj_id}'.")

            pid = int(target["plot_id"])
            _check_massing_numbers(params)
            area_m2 = float(target["area_m2"])
            if not math.isfinite(area_m2) or area_m2 <= 0:
                raise ValueError("地块面积无效，请检查几何后再试。")
            lat_val = float(target["lat"])

            solve_mode = str(params.get("solve_mode") or "height_driven").strip().lower()
            lu_code = str(params.get("landuse_code") or target.get("landuse_code") or "MIX").strip()
            lu_meta = GB_LANDUSE_CATALOG.get(lu_code, GB_LANDUSE_CATALOG["MIX"])
            lu_label = str(params.get("landuse_label") or lu_meta["label"])
            renewal_mode = str(params.get("renewal_mode") or target.get("renewal_mode") or "微更新改造")

            floor_h = max(2.8, min(6.0, float(params.get("floor_height_m") or target.get("floor_height_m") or 3.6)))
            setback_m = max(0.0, min(25.0, float(params.get("setback_m") if params.get("setback_m") is not None else target.get("setback_m", 4.0))))
            tower_cov = max(0.35, min(0.95, float(params.get("tower_coverage_ratio") or target.get("tower_coverage_ratio") or 0.65)))
            bcr = max(0.05, min(0.75, float(params.get("target_bcr") if params.get("target_bcr") is not None else target.get("planned_bcr", 0.32))))
            green_ratio = max(0.05, min(0.85, float(params.get("target_green_ratio") if params.get("target_green_ratio") is not None else max(0.15, round(1.0 - bcr - 0.18, 2)))))
            h_limit = max(6.0, min(250.0, float(params.get("height_limit_m") or target.get("height_limit_m") or 24.0)))

            # Shrinkage factor due to perimeter setback inside the parcel
            eff_side_m = math.sqrt(area_m2)
            buildable_ratio = max(0.35, min(1.0, (max(0.0, eff_side_m - 2.0 * setback_m) / eff_side_m) ** 2))

            if solve_mode == "far_driven":
                target_far = max(0.1, min(12.0, float(params.get("target_far") or target.get("planned_far") or 2.0)))
                podium_h = max(3.0, min(24.0, float(params.get("podium_height_m") or target.get("podium_height_m") or 9.0)))
                podium_floors = max(1.0, podium_h / floor_h)
                effective_bcr = max(0.08, bcr * buildable_ratio)
                podium_far = effective_bcr * podium_floors
                if target_far <= podium_far:
                    height_m = max(3.5, (target_far / effective_bcr) * floor_h)
                    podium_h = min(podium_h, height_m)
                else:
                    rem_far = target_far - podium_far
                    tower_bcr = max(0.05, effective_bcr * tower_cov)
                    tower_floors = rem_far / tower_bcr
                    height_m = podium_h + tower_floors * floor_h
                height_m = round(max(3.5, min(240.0, height_m)), 1)
            else:
                raw_h = params.get("height_m") if params.get("height_m") is not None else params.get("effective_height_m")
                height_m = max(3.5, min(240.0, float(raw_h if raw_h is not None else target.get("effective_height_m", 18.0))))
                podium_h = max(3.0, min(height_m, float(params.get("podium_height_m") or min(12.0, height_m))))
                effective_bcr = max(0.08, bcr * buildable_ratio)
                podium_floors = podium_h / floor_h
                tower_floors = max(0.0, (height_m - podium_h) / floor_h)
                target_far = round(max(0.1, effective_bcr * (podium_floors + tower_floors * tower_cov)), 2)

            notes = str(params.get("notes") or f"{solve_mode} 参数化控高推导")
            conn.execute(
                """
                INSERT OR REPLACE INTO plot_massing_schemes (
                    plot_id, landuse_code, landuse_label, renewal_mode,
                    height_m, height_limit_m, podium_height_m, tower_coverage_ratio,
                    target_far, target_bcr, target_green_ratio, setback_m, floor_height_m, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    pid,
                    lu_code,
                    lu_label,
                    renewal_mode,
                    round(height_m, 1),
                    round(h_limit, 1),
                    round(podium_h, 1),
                    round(tower_cov, 2),
                    round(target_far, 2),
                    round(bcr, 3),
                    round(green_ratio, 3),
                    round(setback_m, 1),
                    round(floor_h, 2),
                    notes,
                    time.time(),
                ],
            ).fetchall()

        updated_plots = self.build_fused_plots_table(proj_id)
        updated_plot = next((p for p in updated_plots if int(p.get("plot_id", 0)) == pid), {})
        massing_fc = self.generate_parametric_massing_geojson(proj_id)
        total_area = sum(float(p.get("area_m2", 0.0)) for p in updated_plots)
        total_gfa = sum(float(p.get("planned_gfa_m2", 0.0)) for p in updated_plots)
        return {
            "status": "ok",
            "project_id": proj_id,
            "plot": updated_plot,
            "massing": massing_fc,
            "district_summary": {
                "plots_count": len(updated_plots),
                "total_area_m2": round(total_area, 1),
                "total_planned_gfa_m2": round(total_gfa, 1),
                "avg_planned_far": round(total_gfa / max(1.0, total_area), 2),
                "solar_coeff": _solar_spacing_coeff_for_lat(lat_val),
            },
        }

    def batch_apply_height_preset(
        self,
        preset: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Batch-apply a skyline & height control preset across all plots in the active project."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        clean_preset = (preset or "human_scale").strip().lower()

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            plots_list = self.build_fused_plots_table(proj_id)
            if clean_preset == "reset_existing":
                conn.execute("DELETE FROM plot_massing_schemes").fetchall()
                plots_out = self.build_fused_plots_table(proj_id)
                return {
                    "status": "ok",
                    "preset": clean_preset,
                    "updated_count": len(plots_out),
                    "plots": plots_out,
                    "massing": self.generate_parametric_massing_geojson(proj_id),
                }

        # Apply outside inner lock via upsert_plot_massing (sorted by syntax accessibility descending)
        sorted_plots = sorted(
            plots_list,
            key=lambda x: (float(x.get("syntax_int_mean", 0.0)), float(x.get("poi_density", 0.0))),
            reverse=True,
        )
        n = max(1, len(sorted_plots))
        for idx, p in enumerate(sorted_plots):
            ratio = idx / max(1, n - 1) if n > 1 else 0.0
            if clean_preset == "heritage_stepped":
                # Front-line core heritage zone low-rise (12m) -> middle transition (18m) -> outer (24-30m)
                h = 12.0 if ratio > 0.65 else (18.0 if ratio > 0.3 else 24.0)
                h_limit = 15.0 if ratio > 0.65 else (21.0 if ratio > 0.3 else 27.0)
                lu = "B4" if ratio > 0.4 else "R2"
                bcr, setback = 0.34, 5.0
            elif clean_preset == "tod_intensive":
                # Highest syntax/transit hub plots get taller stepped TOD towers (up to 78m), outer stays 24-36m
                h = round(78.0 - ratio * 50.0, 1)
                h_limit = round(max(30.0, h + 6.0), 1)
                lu = "B1B2" if ratio < 0.35 else ("MIX" if ratio < 0.7 else "R2")
                bcr, setback = 0.38, 6.0
            else:
                # human_scale default: warm walkable 15m - 24m skyline
                h = round(24.0 - ratio * 9.0, 1)
                h_limit = 27.0
                lu = "MIX" if ratio < 0.5 else "R2"
                bcr, setback = 0.32, 4.5

            self.upsert_plot_massing(
                p["plot_id"],
                {
                    "solve_mode": "height_driven",
                    "height_m": h,
                    "height_limit_m": h_limit,
                    "podium_height_m": min(12.0, round(h * 0.45, 1)),
                    "target_bcr": bcr,
                    "setback_m": setback,
                    "landuse_code": lu,
                    "notes": f"Preset:{clean_preset}",
                },
                project_id=proj_id,
            )

        plots_out = self.build_fused_plots_table(proj_id)
        return {
            "status": "ok",
            "preset": clean_preset,
            "updated_count": len(plots_out),
            "plots": plots_out,
            "massing": self.generate_parametric_massing_geojson(proj_id),
        }

    def generate_parametric_massing_geojson(self, project_id: str | None = None, *, _snapshot=None) -> dict[str, Any]:
        """Generate Shapely-inset setback podium + stepped tower + height envelope GeoJSON FeatureCollection."""
        from shapely import affinity
        from shapely.geometry import mapping, shape

        proj_id = self._resolve_project_id(project_id)
        fc = self.get_fused_plots_geojson(project_id=proj_id, _snapshot=_snapshot)
        features: list[dict[str, Any]] = []

        for feat in fc.get("features", []):
            props = dict(feat.get("properties") or {})
            geom_raw = feat.get("geometry")
            if not geom_raw:
                continue
            try:
                geom = shape(geom_raw)
                if geom.is_empty:
                    continue
            except Exception:
                continue

            pid = int(props.get("plot_id", 0))
            lat_val = float(props["lat"] if props.get("lat") is not None else geom.centroid.y)
            lon_m, lat_m, _ = _metric_factors_for_lat(lat_val)
            # Anisotropic local scale keeps metre setbacks approximately equal along both axes.

            eff_h = float(props.get("effective_height_m", 12.0))
            h_limit = float(props.get("height_limit_m", 24.0))
            podium_h = float(props.get("podium_height_m", min(12.0, eff_h)))
            setback_m = float(props.get("setback_m", 4.0))
            tower_cov = float(props.get("tower_coverage_ratio", 0.65))

            # 1. Envelope (full parcel footprint extruded at height_limit_m)
            features.append({
                "type": "Feature",
                "id": f"env_{pid}",
                "properties": {**props, "tier": "envelope", "height_m": h_limit, "base_height_m": 0.0},
                "geometry": geom_raw,
            })

            # 2. Podium (perimeter setback inside parcel)
            podium_geom = geom
            if setback_m > 0:
                origin = geom.centroid
                planar = affinity.scale(geom, xfact=lon_m, yfact=lat_m, origin=origin)
                inset = planar.buffer(-setback_m, join_style=2)
                if inset.is_empty or inset.area <= 0:
                    features[-1]["properties"]["massing_warning"] = "退距后没有可建范围，仅显示限高轮廓。"
                    continue
                podium_geom = affinity.scale(inset, xfact=1/lon_m, yfact=1/lat_m, origin=origin)

            features.append({
                "type": "Feature",
                "id": f"podium_{pid}",
                "properties": {**props, "tier": "podium", "height_m": min(eff_h, podium_h), "base_height_m": 0.0},
                "geometry": mapping(podium_geom),
            })

            # 3. Stepped Tower (always emit scaled tower polygon so frontend live height sliders extrude towers at 0ms latency)
            scale_f = max(0.45, min(0.88, math.sqrt(tower_cov)))
            tower_geom = affinity.scale(podium_geom, xfact=scale_f, yfact=scale_f, origin="center")
            if not podium_geom.covers(tower_geom):
                # A centroid may be in a courtyard or between detached parcels.
                tower_geom = tower_geom.intersection(podium_geom).buffer(0)
            if not tower_geom.is_empty and tower_geom.area > 0:
                features.append({
                    "type": "Feature",
                    "id": f"tower_{pid}",
                    "properties": {
                        **props,
                        "tier": "tower",
                        "height_m": eff_h,
                        "base_height_m": min(eff_h, podium_h),
                    },
                    "geometry": mapping(tower_geom),
                })

        return {
            "type": "FeatureCollection",
            "features": features,
        }

    def create_custom_plot(
        self,
        name: str,
        coordinates: list[list[float]],
        properties: dict[str, Any] | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate & insert a student-drawn polygon plot into DuckDB `plots` + `plots.parquet` + massing."""
        if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 3:
            raise ValueError("多边形至少需要 3 个有效坐标顶点 [lon, lat]。")

        ring: list[tuple[float, float]] = []
        for pt in coordinates:
            if not isinstance(pt, (list, tuple)) or len(pt) < 2 or any(
                v is None or isinstance(v, bool) for v in pt[:2]
            ):
                raise ValueError("存在无效顶点，请检查经纬度后再绘制。")
            try:
                lon, lat = float(pt[0]), float(pt[1])
            except (TypeError, ValueError):
                raise ValueError("存在无效顶点，请检查经纬度后再绘制。") from None
            if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                raise ValueError(f"坐标超出 WGS-84 合法范围: ({lon}, {lat})")
            ring.append((lon, lat))
        if len(ring) < 3:
            raise ValueError("有效坐标顶点不足 3 个。")
        if ring[0] != ring[-1]:
            ring.append(ring[0])

        from shapely.geometry import Polygon

        poly = Polygon(ring)
        # Never silently trim a crossing ring or credit a minimum lot size.
        if poly.is_empty or not poly.is_valid or poly.area <= 1e-11:
            raise ValueError("手绘地块自相交或面积无效，请调整顶点后再保存。")
        minx, miny, maxx, maxy = poly.bounds
        from pyproj import Geod

        area_m2 = round(abs(Geod(ellps="WGS84").geometry_area_perimeter(poly)[0]), 2)
        if not math.isfinite(area_m2) or area_m2 <= 0:
            raise ValueError("无法计算有效地块面积，请检查坐标。")
        wkt_str = poly.wkt

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        clean_name = (name or "").strip() or "学生手绘更新地块"
        props = dict(properties or {})
        _check_massing_numbers(props)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            self._normalize_geom_crs(conn, "plots")
            # An explicit study polygon is binding. A navigation bbox or empty
            # teaching template is not a verified project boundary.
            source = self._fetch_one(conn, "SELECT payload_json FROM main.stage_bus "
                                    "WHERE stage_code='00' AND key='layer_source_boundary'")
            if source and json.loads(source[0]).get("origin") == "explicit_import":
                covered = self._fetch_one(conn, "SELECT ST_Covers(ST_Union_Agg(geom), "
                                         "ST_SetCRS(ST_GeomFromText(?), 'OGC:CRS84')) FROM boundary", [wkt_str])
                if not covered or not covered[0]:
                    raise ValueError("手绘地块超出已保存的研究范围，请调整地块或先修改研究范围。")
            max_row = self._fetch_one(conn, "SELECT COALESCE(MAX(plot_id), 0) FROM plots")
            new_pid = int(max_row[0]) + 1 if max_row else 1

            conn.execute(
                """
                INSERT INTO plots (plot_id, name, shape_area, min_lon, min_lat, max_lon, max_lat, geom)
                SELECT ?, ?, ?, ?, ?, ?, ?, ST_SetCRS(ST_GeomFromText(?), 'OGC:CRS84')
                """,
                [new_pid, clean_name, area_m2, minx, miny, maxx, maxy, wkt_str],
            ).fetchall()
            conn.execute("INSERT OR REPLACE INTO stage_bus SELECT '00', ?, "
                         "to_json(sha256(ST_AsWKB(geom))), ? FROM plots WHERE plot_id = ?",
                         [f"drawn_plot:{new_pid}", time.time(), new_pid])

            pq_path = self._parquet_dir(proj_id) / "plots.parquet"
            try:
                posix_pq = str(pq_path.resolve()).replace("\\", "/")
                conn.execute(f'COPY (SELECT * FROM plots) TO \'{posix_pq}\' (FORMAT PARQUET)').fetchall()
            except Exception:
                pass

            conn.execute("DROP TABLE IF EXISTS fused_plots").fetchall()
            self._bump_version(proj_id)
            self._mvt_cache.clear()

        if any(k in props for k in ("height_m", "target_far", "landuse_code", "height_limit_m")):
            return self.upsert_plot_massing(new_pid, props, project_id=proj_id)

        plots_out = self.build_fused_plots_table(proj_id)
        created_plot = next((p for p in plots_out if int(p.get("plot_id", 0)) == new_pid), {})
        return {
            "status": "ok",
            "project_id": proj_id,
            "plot": created_plot,
            "massing": self.generate_parametric_massing_geojson(proj_id),
        }

    def delete_custom_plot(self, plot_id: int | str, project_id: str | None = None) -> dict[str, Any]:
        """Delete a plot and its parametric massing scheme from active DuckDB & GeoParquet."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        pid = int(plot_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            matches = conn.execute(
                "SELECT count(*), count(*) FILTER (WHERE b.payload_json = to_json(sha256(ST_AsWKB(p.geom)))) "
                "FROM plots p LEFT JOIN stage_bus b ON b.stage_code='00' AND b.key=? WHERE p.plot_id=?",
                [f"drawn_plot:{pid}", pid],
            ).fetchone()
            if matches != (1, 1):
                raise ValueError("这里只能删除本项目已核实为手绘的地块，导入图层请在资料管理中替换。")
            conn.execute("DELETE FROM stage_bus WHERE stage_code='00' AND key=?", [f"drawn_plot:{pid}"])
            conn.execute("DELETE FROM plots WHERE plot_id = ?", [pid]).fetchall()
            conn.execute("DELETE FROM plot_massing_schemes WHERE plot_id = ?", [pid]).fetchall()
            pq_path = self._parquet_dir(proj_id) / "plots.parquet"
            try:
                posix_pq = str(pq_path.resolve()).replace("\\", "/")
                conn.execute(f'COPY (SELECT * FROM plots) TO \'{posix_pq}\' (FORMAT PARQUET)').fetchall()
            except Exception:
                pass
            conn.execute("DROP TABLE IF EXISTS fused_plots").fetchall()
            self._bump_version(proj_id)
            self._mvt_cache.clear()

        plots_out = self.build_fused_plots_table(proj_id)
        return {
            "status": "ok",
            "deleted_plot_id": pid,
            "plots_count": len(plots_out),
            "massing": self.generate_parametric_massing_geojson(proj_id),
        }

    # ═══════════════════════════════════════════════════════════════════
    # 4. AHP-MPI Multi-Criteria Computation
    # ═══════════════════════════════════════════════════════════════════

    def compute_ahp_mpi(
        self,
        weights: dict[str, float] | None = None,
        overrides: dict[str, dict[str, Any]] | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Compute AHP-weighted Multi-source Perception Index (MPI) and 6D radar scores per plot."""
        from src.core.plot_observations import score

        return score(self.get_diagnostic_plots(project_id), DEFAULT_AHP_WEIGHTS, weights, overrides)

    # ═══════════════════════════════════════════════════════════════════
    # 5. Full-Network rustworkx Space Syntax (No 300-Segment Cap)
    # ═══════════════════════════════════════════════════════════════════

    def analyze_full_network_syntax(
        self,
        project_id: str | None = None,
        snap_tolerance_m: float = 2.5,
        scope_mode: str = "full",
        scope_polygon: dict[str, Any] | None = None,
        buffer_m: float = 0.0,
        include_osm_context: bool = False,
        include_footpaths: bool = True,
        bridge_tolerance_m: float | None = None,
        max_segments: int = 20000,
        check_cancelled: Callable[[], None] | None = None,
        begin_commit: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Compute exact O(N)-RAM multi-radius DepthMapX Integration (R400, R800, Rn) & Brandes Choice.

        Supports three calculation scopes (`full`, `boundary`, `custom_polygon`), optional buffer
        separating computation domain from output domain (eliminating edge effects), optional B2+
        OSM context road fusion with 1-to-1 grade-aware cross-source bridging, and dynamic local
        metric projection centered on the actual road network.
        """
        from shapely.geometry import mapping as shapely_mapping, shape as shapely_shape
        from shapely.validation import make_valid

        from src.core.osm_context_fusion import load_osm_context_meta
        from src.core.syntax_solver import (
            FOOTPATH_FCLASSES,
            build_road_graph_edges,
            solve_space_syntax_exact,
        )

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        clean_mode = (scope_mode or "full").strip().lower()
        if clean_mode not in ("full", "boundary", "custom_polygon"):
            raise ValueError(f"不支持的空间句法范围模式：{scope_mode}")
        buf_m = max(0.0, min(3000.0, float(buffer_m or 0.0)))

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            ctx_meta = load_osm_context_meta(conn)
            use_fused_roads = bool(
                include_osm_context
                and ctx_meta
                and ctx_meta.get("mounted")
                and self._table_exists(conn, "fused_mvt_roads")
                and self._table_count(conn, "fused_mvt_roads") > 0
            )
            osm_data_year = str(ctx_meta.get("snapshot_date") or ctx_meta.get("data_year") or "") if use_fused_roads else ""

            # Build scope polygon (output domain) and optional buffered computation domain
            scope_geom_wkt: str | None = None
            comp_geom_wkt: str | None = None
            scope_geojson_out: dict[str, Any] | None = None

            if clean_mode == "boundary":
                if self._table_count(conn, "boundary") == 0:
                    raise ValueError("当前项目尚未导入研究区域红线（boundary），无法按红线范围计算空间句法。")
                brow = conn.execute(
                    "SELECT ST_AsGeoJSON(ST_MakeValid(ST_Union_Agg(ST_MakeValid(geom)))) FROM boundary WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)"
                ).fetchone()
                if not brow or not brow[0]:
                    raise ValueError("研究区域红线几何为空，无法作为计算范围。")
                scope_geom = make_valid(shapely_shape(json.loads(brow[0])))
                scope_geom_wkt = scope_geom.wkt
                scope_geojson_out = {"type": "Feature", "properties": {"mode": "boundary", "buffer_m": buf_m}, "geometry": shapely_mapping(scope_geom)}
            elif clean_mode == "custom_polygon":
                if not isinstance(scope_polygon, dict):
                    raise ValueError("选择地图手绘范围时必须提供有效的 GeoJSON Polygon。")
                raw_g = scope_polygon.get("geometry") if scope_polygon.get("type") == "Feature" else scope_polygon
                if not isinstance(raw_g, dict) or raw_g.get("type") not in ("Polygon", "MultiPolygon"):
                    raise ValueError("手绘范围必须是 Polygon 或 MultiPolygon 几何对象。")
                scope_geom = make_valid(shapely_shape(raw_g))
                if scope_geom.is_empty or scope_geom.area <= 1e-10:
                    raise ValueError("手绘多边形面积过小或无效，请重新绘制闭合多边形。")
                scope_geom_wkt = scope_geom.wkt
                scope_geojson_out = {"type": "Feature", "properties": {"mode": "custom_polygon", "buffer_m": buf_m}, "geometry": shapely_mapping(scope_geom)}

            if scope_geom_wkt:
                if buf_m > 0.0:
                    from pyproj import CRS, Transformer
                    from shapely.ops import transform

                    center = scope_geom.centroid
                    local = CRS.from_proj4(
                        f"+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m"
                    )
                    forward = Transformer.from_crs(4326, local, always_xy=True).transform
                    inverse = Transformer.from_crs(local, 4326, always_xy=True).transform
                    comp_geom = make_valid(transform(inverse, transform(forward, scope_geom).buffer(buf_m)))
                    comp_geom_wkt = comp_geom.wkt
                else:
                    comp_geom = scope_geom
                    comp_geom_wkt = scope_geom_wkt

            # Query road rows inside computation domain
            if use_fused_roads:
                base_select = """
                    SELECT
                        road_id, osm_id, name, fclass, length_m,
                        min_lon, min_lat, max_lon, max_lat,
                        ST_AsGeoJSON(geom) AS geom_json,
                        COALESCE(data_source, 'user') AS data_source,
                        COALESCE(bridge, 'F') AS bridge,
                        COALESCE(tunnel, 'F') AS tunnel,
                        COALESCE(layer, 0) AS layer
                    FROM fused_mvt_roads
                """
            else:
                base_select = """
                    SELECT
                        road_id, osm_id, name, fclass, length_m,
                        min_lon, min_lat, max_lon, max_lat,
                        ST_AsGeoJSON(geom) AS geom_json,
                        'user' AS data_source,
                        'F' AS bridge,
                        'F' AS tunnel,
                        0 AS layer
                    FROM roads
                """

            where_clauses = ["geom IS NOT NULL", "NOT ST_IsEmpty(geom)"]
            params: list[Any] = []
            if not include_footpaths:
                placeholders = ", ".join(["?"] * len(FOOTPATH_FCLASSES))
                where_clauses.append(f"LOWER(COALESCE(fclass, '')) NOT IN ({placeholders})")
                params.extend(sorted(FOOTPATH_FCLASSES))
            if comp_geom_wkt:
                where_clauses.append("ST_Intersects(geom, ST_SetCRS(ST_GeomFromText(?), 'OGC:CRS84'))")
                params.append(comp_geom_wkt)

            if not use_fused_roads and not self._table_exists(conn, "roads"):
                road_rows = []
            else:
                sql = f"{base_select} WHERE {' AND '.join(where_clauses)} ORDER BY road_id"
                road_rows = conn.execute(sql, params).fetchall()
            source_ids, visible = {}, {}
            if scope_geom_wkt:
                road_rows, source_ids, visible = _clip_syntax_rows(
                    road_rows, comp_geom, scope_geom, check_cancelled=check_cancelled
                )
            n_seg = len(road_rows)

            if n_seg == 0:
                if begin_commit:
                    begin_commit()
                conn.execute("DROP TABLE IF EXISTS road_syntax_v2")
                (self._parquet_dir(proj_id) / "road_syntax_v2.parquet").unlink(missing_ok=True)
                self._bump_version(proj_id)
                self._mvt_cache.clear()
                return {
                    "summary": {
                        "total_segments": 0,
                        "computed_segments": 0,
                        "user_segments": 0,
                        "osm_segments": 0,
                        "stitched_crossings": 0,
                        "mean_int_rn": 0.0,
                        "max_int_rn": 0.0,
                        "mean_int_r400": 0.0,
                        "max_int_r400": 0.0,
                        "mean_int_r800": 0.0,
                        "max_int_r800": 0.0,
                        "mean_choice": 0.0,
                        "max_choice": 0.0,
                        "mean_choice_norm": 0.0,
                        "max_choice_norm": 0.0,
                        "scope_mode": clean_mode,
                        "buffer_m": buf_m,
                        "include_osm_context": use_fused_roads,
                        "include_footpaths": bool(include_footpaths),
                        "osm_data_year": osm_data_year,
                        "weight_model": "legacy_metric_proxy",
                        "scope_geojson": scope_geojson_out,
                        "project_version": self.get_project_version(proj_id),
                        "top_roads": [],
                    },
                    "geojson": {"type": "FeatureCollection", "features": []},
                }

            clamped_max_seg = max(1, min(50000, int(max_segments)))
            if n_seg > clamped_max_seg:
                raise ValueError(
                    f"所选计算范围内路段数达 {n_seg:,} 段，超过安全计算上限 {clamped_max_seg:,} 段。"
                    "请缩小手绘/缓冲范围，或关闭「包含细碎步行小径」后重试。"
                )

            # Dynamic local metric center from actual road network (no hardcoded Changchun coordinates!)
            lons_mid = [0.5 * (float(r[5]) + float(r[7])) for r in road_rows if r[5] is not None and r[7] is not None]
            lats_mid = [0.5 * (float(r[6]) + float(r[8])) for r in road_rows if r[6] is not None and r[8] is not None]
            if not lons_mid or not lats_mid:
                raise ValueError("路网缺少有效经纬度，无法计算空间句法。")
            ref_lon = float(np.mean(lons_mid))
            ref_lat = float(np.mean(lats_mid))
            lon_scale, lat_scale, _ = _metric_factors_for_lat(ref_lat)

            segment_xy_lists: list[list[tuple[float, float]]] = []
            centroids_m = np.zeros((n_seg, 2), dtype=np.float64)
            lengths_m = np.zeros(n_seg, dtype=np.float64)
            geoms_parsed: list[dict[str, Any]] = []
            sources: list[str] = []
            fclasses: list[str] = []
            bridges: list[Any] = []
            tunnels: list[Any] = []
            layers_col: list[Any] = []

            for idx, row in enumerate(road_rows):
                g_str = row[9] or "{}"
                geoms_parsed.append(json.loads(g_str))
                pts = _extract_linestring_coords(g_str)
                lengths_m[idx] = max(5.0, float(row[4] or 50.0))
                sources.append(str(row[10] or "user"))
                fclasses.append(str(row[3] or "residential"))
                bridges.append(row[11])
                tunnels.append(row[12])
                layers_col.append(row[13])
                if pts:
                    xy = [((p[0] - ref_lon) * lon_scale, (p[1] - ref_lat) * lat_scale) for p in pts]
                    segment_xy_lists.append(xy)
                    centroids_m[idx, 0] = float(np.mean([p[0] for p in xy]))
                    centroids_m[idx, 1] = float(np.mean([p[1] for p in xy]))
                else:
                    cx = ((float(row[5]) + float(row[7])) * 0.5 - ref_lon) * lon_scale
                    cy = ((float(row[6]) + float(row[8])) * 0.5 - ref_lat) * lat_scale
                    segment_xy_lists.append([(cx, cy)])
                    centroids_m[idx, 0] = cx
                    centroids_m[idx, 1] = cy

            # Compute transition band around boundary for safe 1-to-1 cross-source bridging
            mask_expand_m = float((ctx_meta or {}).get("mask_expand_m", 0.0))
            eff_bridge_tol = float(bridge_tolerance_m) if bridge_tolerance_m is not None else max(12.0, mask_expand_m + 6.0)
            boundary_band_indices: set[int] | None = None
            if use_fused_roads and self._table_count(conn, "boundary") > 0:
                band_deg = (eff_bridge_tol + 20.0) / (0.5 * (lon_scale + lat_scale))
                band_rows = conn.execute(
                    f"""
                    SELECT r.road_id
                    FROM fused_mvt_roads r,
                         (SELECT ST_SetCRS(ST_Buffer(ST_Boundary(ST_MakeValid(ST_Union_Agg(ST_MakeValid(geom)))), ?), 'OGC:CRS84') AS band_g FROM boundary) b
                    WHERE ST_Intersects(r.geom, b.band_g)
                    """,
                    [band_deg],
                ).fetchall()
                band_ids = {int(br[0]) for br in band_rows}
                boundary_band_indices = {
                    i for i, r in enumerate(road_rows) if source_ids.get(int(r[0]), int(r[0])) in band_ids
                }

            edge_set, synthetic_bridges = build_road_graph_edges(
                segment_xy_lists,
                sources,
                fclasses,
                bridges,
                tunnels,
                layers_col,
                snap_tolerance_m=snap_tolerance_m,
                enable_cross_source_bridge=use_fused_roads,
                bridge_tolerance_m=eff_bridge_tol,
                boundary_band_indices=boundary_band_indices,
            )

            solved = solve_space_syntax_exact(
                n_seg,
                edge_set,
                centroids_m,
                lengths_m,
                check_cancelled=check_cancelled,
            )
            int_r400_arr = solved["int_r400"]
            int_r800_arr = solved["int_r800"]
            int_rn_arr = solved["int_rn"]
            choice_arr = solved["choice_norm"]
            conn_arr = solved["connectivity"]

            # All consumers (map, MVT, export and screening) use the same output domain.
            if scope_geom_wkt:
                keep_indices = [i for i, row in enumerate(road_rows) if int(row[0]) in visible]
                for i in keep_indices:
                    geoms_parsed[i] = shapely_mapping(visible[int(road_rows[i][0])])
                if not keep_indices:
                    if begin_commit:
                        begin_commit()
                    conn.execute("DROP TABLE IF EXISTS road_syntax_v2")
                    (self._parquet_dir(proj_id) / "road_syntax_v2.parquet").unlink(missing_ok=True)
                    self._bump_version(proj_id)
                    self._mvt_cache.clear()
                    return {
                        "summary": {
                            "total_segments": 0,
                            "computed_segments": n_seg,
                            "user_segments": 0,
                            "osm_segments": 0,
                            "stitched_crossings": len(synthetic_bridges),
                            "mean_int_rn": 0.0,
                            "max_int_rn": 0.0,
                            "mean_int_r400": 0.0,
                            "max_int_r400": 0.0,
                            "mean_int_r800": 0.0,
                            "max_int_r800": 0.0,
                            "mean_choice": 0.0,
                            "max_choice": 0.0,
                            "mean_choice_norm": 0.0,
                            "max_choice_norm": 0.0,
                            "scope_mode": clean_mode,
                            "buffer_m": buf_m,
                            "include_osm_context": use_fused_roads,
                            "include_footpaths": bool(include_footpaths),
                            "osm_data_year": osm_data_year,
                            "weight_model": "legacy_metric_proxy",
                            "scope_geojson": scope_geojson_out,
                            "project_version": self.get_project_version(proj_id),
                            "top_roads": [],
                        },
                        "geojson": {"type": "FeatureCollection", "features": []},
                    }
            else:
                keep_indices = list(range(n_seg))

            syntax_df = pd.DataFrame({
                "road_id": [int(road_rows[i][0]) for i in keep_indices],
                "int_r400": [float(int_r400_arr[i]) for i in keep_indices],
                "int_r800": [float(int_r800_arr[i]) for i in keep_indices],
                "int_rn": [float(int_rn_arr[i]) for i in keep_indices],
                "choice_norm": [float(choice_arr[i]) for i in keep_indices],
                "connectivity": [int(conn_arr[i]) for i in keep_indices],
                "degree": [int(conn_arr[i]) for i in keep_indices],
                "data_source": [sources[i] for i in keep_indices],
            })

            src_tbl = "fused_mvt_roads" if use_fused_roads else "roads"
            syntax_df["source_road_id"] = [source_ids.get(rid, rid) for rid in syntax_df["road_id"]]
            geom_sql = "r.geom"
            if scope_geom_wkt:
                syntax_df["visible_wkb"] = [visible[rid].wkb for rid in syntax_df["road_id"]]
                geom_sql = "ST_SetCRS(ST_GeomFromWKB(s.visible_wkb), 'OGC:CRS84')"
            if begin_commit:
                begin_commit()
            conn.register("_tmp_syntax_metrics", syntax_df)
            conn.execute(
                f"""
                CREATE OR REPLACE TABLE road_syntax_v2 AS
                SELECT * EXCLUDE(geom), ST_XMin(geom) AS min_lon, ST_YMin(geom) AS min_lat,
                       ST_XMax(geom) AS max_lon, ST_YMax(geom) AS max_lat, geom
                FROM (
                SELECT
                    s.road_id, s.source_road_id,
                    r.osm_id,
                    r.name,
                    r.fclass,
                    s.int_r400,
                    s.int_r800,
                    s.int_rn,
                    s.choice_norm,
                    s.connectivity,
                    s.degree,
                    s.data_source,
                    {geom_sql} AS geom
                FROM "{src_tbl}" r
                JOIN _tmp_syntax_metrics s ON r.road_id = s.source_road_id
                ) ORDER BY road_id
                """
            )
            conn.unregister("_tmp_syntax_metrics")

            pq_path = self._parquet_dir(proj_id) / "road_syntax_v2.parquet"
            try:
                posix_pq = str(pq_path.resolve()).replace("\\", "/")
                conn.execute(f"COPY (SELECT * FROM road_syntax_v2) TO '{posix_pq}' (FORMAT PARQUET)")
            except Exception:
                pass

            self._bump_version(proj_id)
            self._mvt_cache.clear()

            keep_r400 = np.asarray([int_r400_arr[i] for i in keep_indices], dtype=np.float64)
            keep_r800 = np.asarray([int_r800_arr[i] for i in keep_indices], dtype=np.float64)
            keep_rn = np.asarray([int_rn_arr[i] for i in keep_indices], dtype=np.float64)
            keep_choice = np.asarray([choice_arr[i] for i in keep_indices], dtype=np.float64)

            features: list[dict[str, Any]] = []
            for idx in keep_indices:
                r = road_rows[idx]
                props = {
                    "road_id": int(r[0]),
                    "source_road_id": source_ids.get(int(r[0]), int(r[0])),
                    "osm_id": str(r[1]),
                    "name": str(r[2]),
                    "fclass": str(r[3]),
                    "data_source": sources[idx],
                    "int_r400": float(int_r400_arr[idx]),
                    "int_r800": float(int_r800_arr[idx]),
                    "int_rn": float(int_rn_arr[idx]),
                    "choice_norm": float(choice_arr[idx]),
                    "connectivity": int(conn_arr[idx]),
                    "degree": int(conn_arr[idx]),
                }
                features.append({
                    "type": "Feature",
                    "id": int(r[0]),
                    "properties": props,
                    "geometry": geoms_parsed[idx],
                })

            top_local = np.argsort(-keep_rn)[:10]
            top_roads = [
                {
                    "road_id": int(road_rows[keep_indices[pos]][0]),
                    "name": str(road_rows[keep_indices[pos]][2]),
                    "fclass": str(road_rows[keep_indices[pos]][3]),
                    "data_source": sources[keep_indices[pos]],
                    "int_rn": float(int_rn_arr[keep_indices[pos]]),
                    "int_r800": float(int_r800_arr[keep_indices[pos]]),
                    "int_r400": float(int_r400_arr[keep_indices[pos]]),
                    "choice_norm": float(choice_arr[keep_indices[pos]]),
                    "connectivity": int(conn_arr[keep_indices[pos]]),
                }
                for pos in top_local
            ]

            user_seg_cnt = sum(1 for i in keep_indices if sources[i] == "user")
            osm_seg_cnt = sum(1 for i in keep_indices if sources[i] == "osm_context")

            summary = {
                "total_segments": int(len(keep_indices)),
                "computed_segments": int(n_seg),
                "user_segments": int(user_seg_cnt),
                "osm_segments": int(osm_seg_cnt),
                "stitched_crossings": int(len(synthetic_bridges)),
                "mean_int_rn": round(float(np.mean(keep_rn)), 4),
                "max_int_rn": round(float(np.max(keep_rn)), 4),
                "mean_int_r400": round(float(np.mean(keep_r400)), 4),
                "max_int_r400": round(float(np.max(keep_r400)), 4),
                "mean_int_r800": round(float(np.mean(keep_r800)), 4),
                "max_int_r800": round(float(np.max(keep_r800)), 4),
                "mean_choice": round(float(np.mean(keep_choice)), 6),
                "max_choice": round(float(np.max(keep_choice)), 6),
                "mean_choice_norm": round(float(np.mean(keep_choice)), 6),
                "max_choice_norm": round(float(np.max(keep_choice)), 6),
                "scope_mode": clean_mode,
                "buffer_m": buf_m,
                "include_osm_context": use_fused_roads,
                "include_footpaths": bool(include_footpaths),
                "osm_data_year": osm_data_year,
                "weight_model": "legacy_metric_proxy",
                "scope_geojson": scope_geojson_out,
                "project_version": self.get_project_version(proj_id),
                "top_roads": top_roads,
            }

            return {
                "summary": summary,
                "geojson": {
                    "type": "FeatureCollection",
                    "features": features,
                },
            }

    def get_spatial_syntax_summary(self, project_id: str | None = None) -> dict[str, Any]:
        """Return summary statistics for road_syntax_v2, running analysis if not yet cached."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            if not self._table_exists(conn, "road_syntax_v2") or self._table_count(conn, "road_syntax_v2") == 0:
                pq_path = self._parquet_dir(proj_id) / "road_syntax_v2.parquet"
                if pq_path.exists() and pq_path.stat().st_size > 128:
                    posix_pq = str(pq_path.resolve()).replace("\\", "/")
                    conn.execute("CREATE OR REPLACE TABLE road_syntax_v2 AS SELECT * FROM read_parquet(?)", [posix_pq])
                    self._normalize_geom_crs(conn, "road_syntax_v2")
                else:
                    return self.analyze_full_network_syntax(project_id=proj_id)["summary"]

            agg = conn.execute(
                """
                SELECT
                    COUNT(*),
                    COALESCE(AVG(int_rn), 0.0),
                    COALESCE(MAX(int_rn), 0.0),
                    COALESCE(AVG(int_r400), 0.0),
                    COALESCE(MAX(int_r400), 0.0),
                    COALESCE(AVG(int_r800), 0.0),
                    COALESCE(MAX(int_r800), 0.0),
                    COALESCE(AVG(choice_norm), 0.0),
                    COALESCE(MAX(choice_norm), 0.0)
                FROM road_syntax_v2
                """
            ).fetchall()[0]

            top_rows = conn.execute(
                """
                SELECT road_id, name, fclass, int_rn, int_r800, int_r400, choice_norm, connectivity
                FROM road_syntax_v2
                ORDER BY int_rn DESC, choice_norm DESC
                LIMIT 10
                """
            ).fetchall()

            return {
                "total_segments": int(agg[0]) if agg else 0,
                "mean_int_rn": round(float(agg[1]), 4) if agg else 0.0,
                "max_int_rn": round(float(agg[2]), 4) if agg else 0.0,
                "mean_int_r400": round(float(agg[3]), 4) if agg else 0.0,
                "max_int_r400": round(float(agg[4]), 4) if agg else 0.0,
                "mean_int_r800": round(float(agg[5]), 4) if agg else 0.0,
                "max_int_r800": round(float(agg[6]), 4) if agg else 0.0,
                "mean_choice": round(float(agg[7]), 6) if agg else 0.0,
                "max_choice": round(float(agg[8]), 6) if agg else 0.0,
                "mean_choice_norm": round(float(agg[7]), 6) if agg else 0.0,
                "max_choice_norm": round(float(agg[8]), 6) if agg else 0.0,
                "project_version": self.get_project_version(proj_id),
                "top_roads": [
                    {
                        "road_id": int(r[0]),
                        "name": str(r[1]),
                        "fclass": str(r[2]),
                        "int_rn": round(float(r[3]), 4),
                        "int_r800": round(float(r[4]), 4),
                        "int_r400": round(float(r[5]), 4),
                        "choice_norm": round(float(r[6]), 6),
                        "connectivity": int(r[7]),
                    }
                    for r in top_rows
                ],
            }

    # ═══════════════════════════════════════════════════════════════════
    # 6. Dynamic Local MVT Vector Tiles & Binary TypedArray Buffers
    # ═══════════════════════════════════════════════════════════════════

    def _detect_mvt_bounds_expr(self, conn: duckdb.DuckDBPyConnection) -> str:
        if self._mvt_bounds_use_extent is None:
            try:
                conn.execute(
                    "SELECT ST_AsMVTGeom(ST_Point(0, 0), ST_Extent(ST_TileEnvelope(1, 0, 0)), 4096, 256, true)"
                )
                self._mvt_bounds_use_extent = True
            except Exception:
                self._mvt_bounds_use_extent = False
        return "ST_Extent(ST_TileEnvelope(?, ?, ?))" if self._mvt_bounds_use_extent else "ST_TileEnvelope(?, ?, ?)"

    def get_mvt_tile(
        self,
        layer: str,
        z: int,
        x: int,
        y: int,
        project_id: str | None = None,
        include_osm_context: bool = True,
    ) -> bytes:
        """Generate dynamic Mapbox Vector Tile (.pbf) via DuckDB ST_TileEnvelope + ST_AsMVTGeom + ST_AsMVT.

        When B2+ OSM context is mounted and `include_osm_context=True`, reads directly from
        pre-materialized `fused_mvt_{layer}` tables (zero per-tile ST_Difference overhead).
        """
        from src.core.osm_context_fusion import FUSABLE_LAYERS

        clean_layer = (layer or "").strip().lower()
        if clean_layer not in SUPPORTED_MVT_LAYERS:
            raise ValueError(f"Unsupported MVT layer: {layer}")

        proj_id = self._resolve_project_id(project_id)
        version = self._project_versions.get(proj_id, 1)
        inc_ctx = bool(include_osm_context)
        cache_key = (proj_id, version, clean_layer, inc_ctx, int(z), int(x), int(y))

        with self._lock:
            if cache_key in self._mvt_cache:
                self._mvt_cache.move_to_end(cache_key)
                return self._mvt_cache[cache_key]

        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)

            if clean_layer == "road_syntax_v2" and not self._table_exists(conn, "road_syntax_v2"):
                # Existing demo MVTs can use the bundled cache. A missing tile must
                # never start a new full-network calculation or use another project's data.
                if proj_id != DEFAULT_PROJECT_ID or not self._try_load_cached_table(
                    conn, clean_layer, self._parquet_dir(proj_id) / "road_syntax_v2.parquet"
                ):
                    return b""

            fused_tbl = f"fused_mvt_{clean_layer}"
            use_fused = bool(inc_ctx and clean_layer in FUSABLE_LAYERS and self._table_exists(conn, fused_tbl))
            source_table = fused_tbl if use_fused else clean_layer
            if not self._table_exists(conn, source_table):
                return b""

            min_lon, min_lat, max_lon, max_lat = _tile_to_wgs84_bbox(z, x, y)
            dlon = (max_lon - min_lon) * 0.08
            dlat = (max_lat - min_lat) * 0.08
            q_min_lon, q_max_lon = min_lon - dlon, max_lon + dlon
            q_min_lat, q_max_lat = min_lat - dlat, max_lat + dlat

            src_cols = {
                str(r[0]).lower()
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = 'main' AND table_name = ?",
                    [source_table],
                ).fetchall()
            }
            ds_expr = "CAST(data_source AS VARCHAR)" if "data_source" in src_cols else "'user'"
            dy_expr = "COALESCE(CAST(data_year AS VARCHAR), '')" if "data_year" in src_cols else "''"
            snapshot_expr = "CAST(snapshot_date AS VARCHAR)" if "snapshot_date" in src_cols else "''"
            he_expr = "COALESCE(CAST(height_estimated AS BOOLEAN), FALSE)" if "height_estimated" in src_cols else "FALSE"
            fe_expr = "COALESCE(CAST(floor_estimated AS BOOLEAN), FALSE)" if "floor_estimated" in src_cols else "FALSE"
            hm_expr = "COALESCE(CAST(height_method AS VARCHAR), '')" if "height_method" in src_cols else "''"
            hs_expr = (
                "COALESCE(NULLIF(CAST(height_source AS VARCHAR), ''), 'user')"
                if "height_source" in src_cols
                else ds_expr
            )
            hc_expr = "TRY_CAST(height_confidence AS DOUBLE)" if "height_confidence" in src_cols else "NULL::DOUBLE"

            layer_props_sql: dict[str, str] = {
                "buildings": f"""
                    'bldg_id': bldg_id,
                    'floor': CAST(floor AS DOUBLE),
                    'height_m': CAST(height_m AS DOUBLE),
                    'is_historical': COALESCE(CAST(is_historical AS BOOLEAN), FALSE),
                    'prop_style': COALESCE(CAST(prop_style AS VARCHAR), ''),
                    'hist_name': COALESCE(CAST(hist_name AS VARCHAR), ''),
                    'data_source': {ds_expr},
                    'snapshot_date': {snapshot_expr},
                    'data_year': {dy_expr},
                    'height_estimated': {he_expr},
                    'floor_estimated': {fe_expr},
                    'height_method': {hm_expr},
                    'height_source': {hs_expr},
                    'height_confidence': {hc_expr}
                """,
                "landuse": f"""
                    'lu_id': lu_id,
                    'class_code': class_code,
                    'lu_type': lu_type,
                    'gb_code': gb_code,
                    'color': color,
                    'data_source': {ds_expr},
                    'snapshot_date': {snapshot_expr},
                    'data_year': {dy_expr}
                """,
                "roads": f"""
                    'road_id': road_id,
                    'name': name,
                    'fclass': fclass,
                    'level': level,
                    'road_type': road_type,
                    'data_source': {ds_expr},
                    'snapshot_date': {snapshot_expr},
                    'data_year': {dy_expr}
                """,
                "rails": f"""
                    'rail_id': rail_id,
                    'name': name,
                    'fclass': fclass,
                    'data_source': {ds_expr},
                    'snapshot_date': {snapshot_expr},
                    'data_year': {dy_expr}
                """,
                "water": f"""
                    'water_id': water_id,
                    'name': name,
                    'fclass': fclass,
                    'data_source': {ds_expr},
                    'snapshot_date': {snapshot_expr},
                    'data_year': {dy_expr}
                """,
                "road_syntax_v2": """
                    'road_id': road_id,
                    'name': name,
                    'fclass': fclass,
                    'int_r400': int_r400,
                    'int_r800': int_r800,
                    'int_rn': int_rn,
                    'choice_norm': choice_norm,
                    'connectivity': connectivity
                """,
                "plots": """
                    'plot_id': plot_id,
                    'name': name,
                    'shape_area': shape_area
                """,
                "boundary": """
                    'id': id,
                    'name': name,
                    'area_m2': area_m2
                """,
            }

            cnt_row = conn.execute(
                f"""
                SELECT COUNT(*)
                FROM "{source_table}"
                WHERE max_lon >= ? AND min_lon <= ?
                  AND max_lat >= ? AND min_lat <= ?
                """,
                [q_min_lon, q_max_lon, q_min_lat, q_max_lat],
            ).fetchall()[0]

            if not cnt_row or int(cnt_row[0]) == 0:
                tile_bytes = b""
            else:
                bounds_expr = self._detect_mvt_bounds_expr(conn)
                props_expr = layer_props_sql[clean_layer]
                sql = f"""
                WITH clipped AS (
                    SELECT
                        ST_AsMVTGeom(
                            ST_Transform(geom, 'EPSG:4326', 'EPSG:3857', always_xy := true),
                            {bounds_expr},
                            4096,
                            256,
                            true
                        ) AS mvt_geom,
                        *
                    FROM "{source_table}"
                    WHERE max_lon >= ? AND min_lon <= ?
                      AND max_lat >= ? AND min_lat <= ?
                      AND ST_Intersects(geom, ST_MakeEnvelope(?, ?, ?, ?))
                )
                SELECT ST_AsMVT(
                    {{
                        'geom': mvt_geom,
                        {props_expr}
                    }},
                    ?
                )
                FROM clipped
                WHERE mvt_geom IS NOT NULL AND NOT ST_IsEmpty(mvt_geom)
                """
                params = [
                    int(z), int(x), int(y),
                    q_min_lon, q_max_lon, q_min_lat, q_max_lat,
                    q_min_lon, q_min_lat, q_max_lon, q_max_lat,
                    clean_layer,
                ]
                rows = conn.execute(sql, params).fetchall()
                raw_blob = rows[0][0] if rows else None
                tile_bytes = bytes(raw_blob) if raw_blob else b""

        with self._lock:
            self._mvt_cache[cache_key] = tile_bytes
            self._mvt_cache.move_to_end(cache_key)
            while len(self._mvt_cache) > self._mvt_cache_max:
                self._mvt_cache.popitem(last=False)

        return tile_bytes

    def get_binary_layer(self, layer: str, project_id: str | None = None) -> bytes:
        """Pack [uint32 header_len][UTF-8 JSON header][Float32Array raw bytes] for zero-copy Deck.GL layers."""
        clean_layer = (layer or "").strip().lower()
        if clean_layer not in SUPPORTED_BINARY_LAYERS:
            raise ValueError(f"Unsupported binary layer: {layer}")

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)

            if clean_layer == "gvi":
                fields = ["lon", "lat", "gvi", "svf", "bvi"]
                df = conn.execute("SELECT lon, lat, gvi, svf, bvi FROM gvi ORDER BY point_id").df()
            elif clean_layer == "poi":
                fields = ["lon", "lat", "weight", "category_code"]
                df = conn.execute(
                    """
                    SELECT
                        lon,
                        lat,
                        1.0 AS weight,
                        CAST(ABS(HASH(category)) % 12 AS DOUBLE) AS category_code
                    FROM poi
                    ORDER BY poi_id
                    """
                ).df()
            elif clean_layer == "traffic":
                fields = ["lon", "lat", "volume", "congestion"]
                df = conn.execute("SELECT lon, lat, volume, congestion FROM traffic ORDER BY node_id").df()
            else:  # nlp
                fields = ["lon", "lat", "sentiment"]
                df = conn.execute("SELECT lon, lat, sentiment FROM nlp WHERE lon IS NOT NULL AND lat IS NOT NULL ORDER BY doc_id").df()

        missing = np.nan if clean_layer == "gvi" else 0.0
        arr = np.ascontiguousarray(df[fields].to_numpy(dtype=np.float32, na_value=missing))
        header_dict = {
            "layer": clean_layer,
            "count": int(arr.shape[0]),
            "stride": int(len(fields)),
            "fields": fields,
        }
        if clean_layer == "gvi":
            header_dict["units"] = {"gvi": "percent_points", "svf": "percent_points"}
        header_bytes = json.dumps(header_dict, ensure_ascii=False).encode("utf-8")
        # Pad header to 4-byte alignment so Float32Array(buffer, offset) is always 4-byte aligned in JS
        pad_len = (4 - (len(header_bytes) % 4)) % 4
        if pad_len:
            header_bytes += b" " * pad_len

        return struct.pack("<I", len(header_bytes)) + header_bytes + arr.tobytes()

    def get_layer_geojson(
        self,
        layer: str,
        limit: int | None = 50000,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Return GeoJSON FeatureCollection for a spatial table (limit=None exports all rows deterministically)."""
        clean_layer = (layer or "").strip().lower()
        if clean_layer in ("plots", "fused_plots"):
            return self.get_fused_plots_geojson(project_id=project_id)

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)

            if clean_layer == "road_syntax_v2" and not self._table_exists(conn, "road_syntax_v2"):
                return self.analyze_full_network_syntax(project_id=proj_id)["geojson"]

            if not self._table_exists(conn, clean_layer):
                raise ValueError(f"Unknown spatial layer: {layer}")

            cols_info = conn.execute(f'DESCRIBE "{clean_layer}"').fetchall()
            all_col_names = [str(c[0]) for c in cols_info]
            prop_cols = [
                c
                for c in all_col_names
                if c not in ("geom", "min_lon", "min_lat", "max_lon", "max_lat")
            ]
            select_cols = ", ".join(f'"{c}"' for c in prop_cols)
            total_row = conn.execute(f'SELECT COUNT(*) FROM "{clean_layer}"').fetchone()
            total_count = int(total_row[0] or 0) if total_row else 0

            # Deterministic ordering so formal exports never depend on table scan order
            order_parts: list[str] = []
            for pk_cand in ("bldg_id", "road_id", "lu_id", "plot_id", "water_id", "rail_id", "poi_id", "id"):
                if pk_cand in all_col_names:
                    order_parts.append(f'"{pk_cand}"')
                    break
            for b_col in ("min_lon", "min_lat", "max_lon", "max_lat"):
                if b_col in all_col_names:
                    order_parts.append(f'"{b_col}"')
            if "geom" in all_col_names:
                order_parts.append("ST_AsWKB(geom)")
            order_sql = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""

            if limit is None:
                rows = conn.execute(
                    f'SELECT {select_cols}, ST_AsGeoJSON(geom) AS _geojson FROM "{clean_layer}"{order_sql}'
                ).fetchall()
            else:
                rows = conn.execute(
                    f'SELECT {select_cols}, ST_AsGeoJSON(geom) AS _geojson FROM "{clean_layer}"{order_sql} LIMIT ?',
                    [max(1, int(limit))],
                ).fetchall()

            features: list[dict[str, Any]] = []
            for idx, r in enumerate(rows):
                props = {prop_cols[i]: r[i] for i in range(len(prop_cols))}
                geom_str = r[len(prop_cols)]
                features.append({
                    "type": "Feature",
                    "id": idx + 1,
                    "properties": props,
                    "geometry": json.loads(geom_str) if geom_str else None,
                })

            return {
                "type": "FeatureCollection",
                "features": features,
                "total_count": total_count,
                "truncated": len(features) < total_count,
            }

    def get_layer_gdf(
        self,
        layer: str,
        limit: int | None = 50000,
        project_id: str | None = None,
    ) -> tuple[Any, int]:
        """Fast direct DuckDB WKB -> GeoDataFrame loader for formal exports (skips GeoJSON round-trip)."""
        import geopandas as gpd
        import shapely

        clean_layer = (layer or "").strip().lower()
        if clean_layer in ("plots", "fused_plots"):
            fc = self.get_fused_plots_geojson(project_id=project_id)
            feats = fc.get("features") or []
            total_c = int(fc.get("total_count", len(feats)))
            if not feats:
                return None, total_c
            gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
            return (gdf if not gdf.empty else None), max(total_c, len(gdf))

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)

            if not self._table_exists(conn, clean_layer):
                raise ValueError(f"Unknown spatial layer: {layer}")

            cols_info = conn.execute(f'DESCRIBE "{clean_layer}"').fetchall()
            all_col_names = [str(c[0]) for c in cols_info]
            prop_cols = [
                c
                for c in all_col_names
                if c not in ("geom", "min_lon", "min_lat", "max_lon", "max_lat")
            ]
            select_cols = ", ".join(f'"{c}"' for c in prop_cols)
            total_row = conn.execute(f'SELECT COUNT(*) FROM "{clean_layer}"').fetchone()
            total_count = int(total_row[0] or 0) if total_row else 0
            if total_count == 0:
                return None, 0

            order_parts: list[str] = []
            for pk_cand in ("bldg_id", "road_id", "lu_id", "plot_id", "water_id", "rail_id", "poi_id", "id"):
                if pk_cand in all_col_names:
                    order_parts.append(f'"{pk_cand}"')
                    break
            for b_col in ("min_lon", "min_lat", "max_lon", "max_lat"):
                if b_col in all_col_names:
                    order_parts.append(f'"{b_col}"')
            if "geom" in all_col_names:
                order_parts.append("ST_AsWKB(geom)")
            order_sql = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""

            if select_cols:
                sql = f'SELECT {select_cols}, ST_AsWKB(geom) AS _wkb FROM "{clean_layer}"{order_sql}'
            else:
                sql = f'SELECT ST_AsWKB(geom) AS _wkb FROM "{clean_layer}"{order_sql}'

            if limit is None:
                df = conn.execute(sql).fetchdf()
            else:
                df = conn.execute(f"{sql} LIMIT ?", [max(1, int(limit))]).fetchdf()

            if df.empty:
                return None, total_count

            wkb_series = df.pop("_wkb")
            wkb_vals = [bytes(v) if isinstance(v, (bytearray, memoryview)) else v for v in wkb_series.tolist()]
            geoms = shapely.from_wkb(wkb_vals, on_invalid="ignore")
            gdf = gpd.GeoDataFrame(df, geometry=geoms, crs="EPSG:4326")
            if gdf.empty:
                return None, total_count
            return gdf, max(total_count, len(gdf))

    def ingest_local_file(
        self,
        layer_type: str,
        file_path: str | Path,
        project_id: str | None = None,
        source_crs: str | None = None,
        coord_system: str | None = None,
    ) -> dict[str, Any]:
        """Ingest a local vector or tabular file into the project's DuckDB workspace without modifying data/gis/."""
        clean_layer = (layer_type or "").strip().lower()
        return self.ingest_local_layers(
            {clean_layer: Path(file_path)},
            project_id,
            source_crs,
            coord_system=coord_system,
        )[clean_layer]

    def ingest_local_layers(
        self,
        sources: dict[str, Path],
        project_id: str | None = None,
        source_crs: str | None = None,
        check_cancelled: Callable[[], None] | None = None,
        before_commit: Callable[[], None] | None = None,
        coord_system: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Validate and replace a batch of project layers together."""
        vector_readers = {
            "boundary": self._ingest_boundary, "plots": self._ingest_plots,
            "buildings": self._ingest_buildings, "landuse": self._ingest_landuse,
            "roads": self._ingest_roads, "rails": self._ingest_rails, "water": self._ingest_water,
        }
        csv_readers = {
            "poi": self._ingest_poi, "traffic": self._ingest_traffic,
            "gvi": self._ingest_gvi, "nlp": self._ingest_nlp,
        }
        if source_crs and len(sources) != 1:
            raise ValueError("手动源坐标系只适用于单个未标注文件，请逐个导入。")
        for layer, source in sources.items():
            if layer not in vector_readers and layer not in csv_readers:
                raise ValueError(f"不支持的图层类型：{layer}")
            if not source.is_file():
                raise FileNotFoundError(f"文件不存在：{source}")

        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            pq_dir = self._parquet_dir(proj_id)
            raw_dir = self._project_dir(proj_id) / "raw"

            with TemporaryDirectory(prefix="ingest-", dir=raw_dir) as staging:
                normalized_sources = {
                    layer: self._normalize_import_source(
                        source, layer, Path(staging), source_crs, coord_system=coord_system
                    )
                    if layer in vector_readers else source
                    for layer, source in sources.items()
                }
                results = {}
                conn.execute("BEGIN TRANSACTION")
                try:
                    for layer, source in normalized_sources.items():
                        if check_cancelled:
                            check_cancelled()
                        staged_parquet = Path(staging) / f"{layer}.parquet"
                        if layer == "plots":
                            conn.execute("""
                                CREATE TEMP TABLE _previous_plots AS
                                SELECT p.plot_id, p.geom FROM plots p
                                JOIN plot_massing_schemes s ON s.plot_id = p.plot_id
                            """)
                        conn.execute(f'DROP TABLE IF EXISTS "{layer}"')
                        if layer in vector_readers:
                            cnt = vector_readers[layer](conn, source, staged_parquet)
                        else:
                            cnt = csv_readers[layer](
                                conn, staged_parquet, custom_csv=source, coord_system=coord_system
                            )
                        if cnt == 0:
                            raise ValueError(f"{layer} 图层没有可入库的有效记录。")
                        info = {"file": sources[layer].name, "count": cnt}
                        if layer == "plots":
                            info["archived_schemes"] = self._reconcile_plot_schemes(conn)
                            conn.execute("DELETE FROM stage_bus WHERE stage_code='00' AND starts_with(key,'drawn_plot:')")
                        if layer == "boundary":
                            # Same geometry revision as boundary_export._snapshot. Only explicit
                            # imports (including saved sketches), never demo/seed initialization.
                            revision = conn.execute("""
                                SELECT md5(string_agg(sig, '' ORDER BY sig))
                                FROM (SELECT md5(ST_AsWKB(geom)) AS sig FROM main.boundary)
                            """).fetchone()[0]
                            info.update(origin="explicit_import", revision=revision)
                        conn.execute(
                            "INSERT OR REPLACE INTO stage_bus VALUES ('00', ?, ?, ?)",
                            [f"layer_source_{layer}", json.dumps(info), time.time()],
                        )
                        results[layer] = {
                            "status": "ok", "project_id": proj_id, "layer": layer,
                            "feature_count": int(cnt), "source_path": str(sources[layer]),
                            **({"archived_schemes": info["archived_schemes"]} if layer == "plots" else {}),
                        }
                    if "roads" in sources:
                        conn.execute("DROP TABLE IF EXISTS road_syntax_v2")
                    conn.execute("DROP TABLE IF EXISTS fused_plots")
                    if before_commit:
                        before_commit()
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise

                # Re-materialize B2+ spatial cookie-cutter masks whenever user layers change
                from src.core.osm_context_fusion import load_osm_context_meta, rebuild_materialized_fusion_tables

                ctx_meta = load_osm_context_meta(conn)
                if ctx_meta and ctx_meta.get("mounted"):
                    try:
                        fused_counts = rebuild_materialized_fusion_tables(conn, pq_dir, meta=ctx_meta)
                        ctx_meta["fused_counts"] = fused_counts
                        conn.execute(
                            "INSERT OR REPLACE INTO stage_bus VALUES ('00', 'osm_context_meta', ?, ?)",
                            [json.dumps(ctx_meta, ensure_ascii=False), time.time()],
                        )
                    except Exception as exc:
                        logger.warning("重建物化融合层失败：%s", exc)

                self._bump_version(proj_id)
                self._mvt_cache.clear()
                ver = self.get_project_version(proj_id)
                for layer_res in results.values():
                    layer_res["project_version"] = ver
                for layer in sources:
                    cache = pq_dir / f"{layer}.parquet"
                    staged = Path(staging) / cache.name
                    try:
                        if staged.exists():
                            staged.replace(cache)
                        else:
                            cache.unlink(missing_ok=True)
                    except OSError as exc:
                        logger.warning("图层 %s 已提交，Parquet 缓存更新失败：%s", layer, exc)
                if "roads" in sources:
                    try:
                        (pq_dir / "road_syntax_v2.parquet").unlink(missing_ok=True)
                    except OSError as exc:
                        logger.warning("旧路网句法缓存暂时无法删除：%s", exc)
            if proj_id == get_active_project_id():
                self.sync_site_context(self.get_active_project())
            return results

    @staticmethod
    def _reconcile_plot_schemes(conn: duckdb.DuckDBPyConnection) -> int:
        """Run in the replacement transaction; repeated IDs are not a spatial identity."""
        if conn.execute("SELECT COUNT(*) <> COUNT(DISTINCT plot_id) FROM plots").fetchone()[0]:
            raise ValueError("地块编号重复或缺失，请检查 OBJECTID 是否唯一；原图层未替换。")
        # Keep only unambiguous, spatially identical parcels. Archive edits, never transfer
        # a user's design to unrelated geometry just because IDs were numbered from 1.
        conn.execute("""
            CREATE TEMP TABLE _detached_schemes AS
            SELECT current_timestamp AS archived_at, s.*, ST_AsWKB(o.geom) AS old_geometry_wkb
            FROM plot_massing_schemes s
            LEFT JOIN (SELECT *, count(*) OVER (PARTITION BY plot_id) AS n FROM _previous_plots) o
              ON s.plot_id = o.plot_id
            LEFT JOIN plots p ON p.plot_id = s.plot_id
            -- Ignore only sub-mm serialization drift from GeoJSON round trips.
            WHERE o.n IS DISTINCT FROM 1 OR (
                ST_Equals(o.geom, p.geom) OR (
                    NOT ST_IsEmpty(ST_ReducePrecision(o.geom, 1e-10)) AND
                    ST_Equals(ST_ReducePrecision(o.geom, 1e-10), ST_ReducePrecision(p.geom, 1e-10))
                )
            ) IS NOT TRUE
        """)
        count = conn.execute("SELECT count(DISTINCT plot_id) FROM _detached_schemes").fetchone()[0]
        if count:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS plot_massing_archive AS SELECT * FROM _detached_schemes LIMIT 0;
                INSERT INTO plot_massing_archive BY NAME SELECT * FROM _detached_schemes;
                DELETE FROM plot_massing_schemes WHERE plot_id IN (SELECT plot_id FROM _detached_schemes)
            """)
        conn.execute("DROP TABLE _detached_schemes; DROP TABLE _previous_plots")
        return count

    @staticmethod
    def _parse_kml_placemarks_to_gdf(kml_bytes: bytes):
        """Parse KML Placemark Point/LineString/Polygon/MultiGeometry via stdlib ElementTree."""
        import xml.etree.ElementTree as ET
        import geopandas as gpd
        from shapely.geometry import (
            LineString,
            MultiLineString,
            MultiPoint,
            MultiPolygon,
            Point,
            Polygon,
        )

        def _strip_ns(tag: str) -> str:
            return tag.rsplit("}", 1)[-1] if "}" in tag else tag

        def _parse_coord_text(raw_text: str | None) -> list[tuple[float, float]]:
            pts: list[tuple[float, float]] = []
            for token in (raw_text or "").strip().split():
                parts = token.split(",")
                if len(parts) >= 2:
                    try:
                        lon = float(parts[0])
                        lat = float(parts[1])
                        if math.isfinite(lon) and math.isfinite(lat):
                            pts.append((lon, lat))
                    except ValueError:
                        continue
            return pts

        def _extract_geoms(elem: ET.Element) -> list[Any]:
            tag = _strip_ns(elem.tag)
            if tag == "Point":
                for child in elem.iter():
                    if _strip_ns(child.tag) == "coordinates":
                        pts = _parse_coord_text(child.text)
                        if pts:
                            return [Point(pts[0])]
                return []
            if tag == "LineString":
                for child in elem.iter():
                    if _strip_ns(child.tag) == "coordinates":
                        pts = _parse_coord_text(child.text)
                        if len(pts) >= 2:
                            return [LineString(pts)]
                return []
            if tag == "Polygon":
                outer: list[tuple[float, float]] | None = None
                holes: list[list[tuple[float, float]]] = []
                for child in elem:
                    ctag = _strip_ns(child.tag)
                    if ctag == "outerBoundaryIs":
                        for sub in child.iter():
                            if _strip_ns(sub.tag) == "coordinates":
                                pts = _parse_coord_text(sub.text)
                                if len(pts) >= 3:
                                    if pts[0] != pts[-1]:
                                        pts.append(pts[0])
                                    outer = pts
                                break
                    elif ctag == "innerBoundaryIs":
                        for sub in child.iter():
                            if _strip_ns(sub.tag) == "coordinates":
                                pts = _parse_coord_text(sub.text)
                                if len(pts) >= 3:
                                    if pts[0] != pts[-1]:
                                        pts.append(pts[0])
                                    holes.append(pts)
                                break
                if outer and len(outer) >= 4:
                    poly = Polygon(outer, holes)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    if not poly.is_empty:
                        return [poly]
                return []
            if tag == "MultiGeometry":
                collected: list[Any] = []
                for child in elem:
                    collected.extend(_extract_geoms(child))
                if not collected:
                    return []
                gtypes = {g.geom_type for g in collected}
                if gtypes <= {"Polygon", "MultiPolygon"}:
                    polys: list[Polygon] = []
                    for g in collected:
                        polys.extend(list(g.geoms) if g.geom_type == "MultiPolygon" else [g])
                    return [MultiPolygon(polys) if len(polys) > 1 else polys[0]]
                if gtypes <= {"LineString", "MultiLineString"}:
                    lines: list[LineString] = []
                    for g in collected:
                        lines.extend(list(g.geoms) if g.geom_type == "MultiLineString" else [g])
                    return [MultiLineString(lines) if len(lines) > 1 else lines[0]]
                if gtypes <= {"Point", "MultiPoint"}:
                    points: list[Point] = []
                    for g in collected:
                        points.extend(list(g.geoms) if g.geom_type == "MultiPoint" else [g])
                    return [MultiPoint(points) if len(points) > 1 else points[0]]
                return collected
            return []

        root = ET.fromstring(kml_bytes)
        records: list[dict[str, Any]] = []
        geometries: list[Any] = []
        for elem in root.iter():
            if _strip_ns(elem.tag) != "Placemark":
                continue
            name_val = ""
            desc_val = ""
            pm_geoms: list[Any] = []
            for child in elem:
                ctag = _strip_ns(child.tag)
                if ctag == "name" and child.text:
                    name_val = child.text.strip()
                elif ctag == "description" and child.text:
                    desc_val = child.text.strip()
                elif ctag in {"Point", "LineString", "Polygon", "MultiGeometry"}:
                    pm_geoms.extend(_extract_geoms(child))
            for g in pm_geoms:
                records.append({"name": name_val or f"KML要素_{len(records) + 1}", "description": desc_val})
                geometries.append(g)
        if not geometries:
            return gpd.GeoDataFrame({"name": [], "description": []}, geometry=[], crs="EPSG:4326")
        return gpd.GeoDataFrame(records, geometry=geometries, crs="EPSG:4326")

    @classmethod
    def _read_kml_or_kmz(cls, source: Path, staging: Path):
        import geopandas as gpd

        kml_path = source
        if source.suffix.lower() == ".kmz":
            from src.utils.safe_zip import safe_extract_zip

            kmz_dir = staging / "kmz_unpacked"
            kmz_dir.mkdir(parents=True, exist_ok=True)
            safe_extract_zip(source, kmz_dir)
            kml_files = sorted(p for p in kmz_dir.rglob("*") if p.is_file() and p.suffix.lower() == ".kml")
            if not kml_files:
                raise ValueError("KMZ 压缩包内未找到 .kml 矢量文件。")
            kml_path = kml_files[0]

        data = None
        try:
            data = gpd.read_file(kml_path)
            if data is not None and not data.empty:
                from shapely import force_2d

                data = data.copy()
                data["geometry"] = data.geometry.apply(lambda g: force_2d(g) if g is not None else None)
                if data.crs is None:
                    data = data.set_crs("EPSG:4326")
        except Exception:
            data = None

        if data is None or data.empty:
            data = cls._parse_kml_placemarks_to_gdf(kml_path.read_bytes())
        if data.empty:
            raise ValueError("KML/KMZ 文件中未解析到有效的点/线/面要素。")
        return data

    @staticmethod
    def _read_dxf_vector(source: Path, layer: str, source_crs: str | None):
        import geopandas as gpd
        from shapely.geometry import shape

        from desktop.backend.harness_modeling.cad_dxf import import_and_audit_dxf

        audit = import_and_audit_dxf(source.read_bytes(), filename=source.name, source_crs=source_crs)
        if audit.get("status") == "blocked":
            raise ValueError(str(audit.get("guidance") or "DXF 解析失败，请先另存为 AutoCAD 2010 DXF。"))

        overlay_fc = audit.get("overlay_geojson") or {}
        preview_fc = audit.get("preview_geojson") or {}
        feats = list(overlay_fc.get("features") or [])
        crs_val: str | None = "EPSG:4326" if feats else None

        if not feats:
            feats = list(preview_fc.get("features") or [])
            if not feats:
                raise ValueError("DXF 文件中未检测到有效的闭合多段线或线段要素。")
            crs_val = source_crs.strip() if isinstance(source_crs, str) and source_crs.strip() else None
            if crs_val is None and audit.get("coord_diag") == "degrees_wgs84_suspected":
                crs_val = "EPSG:4326"

        want_poly = layer in {"boundary", "plots", "buildings", "landuse"}
        want_line = layer in {"roads", "rails"}
        rows: list[dict[str, Any]] = []
        geoms: list[Any] = []
        for idx, feat in enumerate(feats):
            g_raw = feat.get("geometry")
            if not g_raw:
                continue
            geom = shape(g_raw)
            if geom.is_empty:
                continue
            if want_poly and geom.geom_type not in {"Polygon", "MultiPolygon"}:
                continue
            if want_line and geom.geom_type not in {"LineString", "MultiLineString"}:
                continue
            props = dict(feat.get("properties") or {})
            name_val = str(props.get("name") or props.get("dxf_layer") or f"{layer}_{idx + 1}")
            rows.append({"name": name_val, "dxf_layer": str(props.get("dxf_layer") or "0")})
            geoms.append(geom)

        if not geoms:
            expected_zh = "闭合多边形" if want_poly else ("线段/多段线" if want_line else "矢量要素")
            raise ValueError(f"DXF 中未找到适用于「{layer}」图层的{expected_zh}。")
        return gpd.GeoDataFrame(rows, geometry=geoms, crs=crs_val)

    @classmethod
    def _apply_coord_system_gdf(cls, gdf, coord_system: str | None):
        cs = cls._normalize_coord_system(coord_system)
        if cs == "wgs84":
            return gdf
        from shapely.ops import transform as shapely_transform
        from src.utils.geo_transform import bd09_to_wgs84, gcj02_to_wgs84_safe

        conv = gcj02_to_wgs84_safe if cs == "gcj02" else bd09_to_wgs84

        def _tx(x, y, z=None):
            if hasattr(x, "__iter__"):
                xs, ys = [], []
                for xi, yi in zip(x, y):
                    wx, wy = conv(float(xi), float(yi))
                    xs.append(wx)
                    ys.append(wy)
                return (xs, ys) if z is None else (xs, ys, z)
            wx, wy = conv(float(x), float(y))
            return (wx, wy) if z is None else (wx, wy, z)

        out = gdf.copy()
        out["geometry"] = out.geometry.apply(lambda g: shapely_transform(_tx, g) if g is not None and not g.is_empty else g)
        return out

    @classmethod
    def _normalize_import_source(
        cls,
        source: Path,
        layer: str,
        staging: Path,
        source_crs: str | None,
        coord_system: str | None = None,
    ) -> Path:
        import geopandas as gpd

        try:
            from pyproj import CRS

            suffix = source.suffix.lower()
            if suffix == ".gpkg":
                import pyogrio

                # GDAL otherwise reads the first layer and only logs a warning.
                # Do not guess which geometry should replace a saved project layer.
                layers = [name for name, geom in pyogrio.list_layers(source) if geom is not None]
                if not layers:
                    raise ValueError("此 GPKG 不含空间图层。请选择带几何数据的文件。")
                if len(layers) != 1:
                    raise ValueError(f"此 GPKG 有 {len(layers)} 个空间图层。请将目标图层单独导出后再导入。")
                data = gpd.read_file(source, layer=layers[0])
            elif suffix in {".kml", ".kmz"}:
                data = cls._read_kml_or_kmz(source, staging)
            elif suffix == ".dxf":
                data = cls._read_dxf_vector(source, layer, source_crs)
            else:
                data = gpd.read_file(source)
            # A one-file hint may supply a missing CRS, never redefine a tagged dataset.
            # Compare definitions, not labels: CRS84 and EPSG:4326 use different axis metadata.
            if source_crs:
                if not isinstance(source_crs, str):
                    raise ValueError("请填写有效的源坐标系，例如 EPSG:3857。")
                hint = CRS.from_user_input(source_crs.strip())
                if data.crs is None:
                    data = data.set_crs(hint)
                elif not CRS.from_user_input(data.crs).equals(hint, ignore_axis_order=True):
                    if suffix != ".dxf":
                        raise ValueError("文件自带坐标系与手填值冲突，未替换图层。请清空手填值后重新导入。")
            if data.crs is None:
                raise ValueError("文件缺少坐标系。请在图层导入面板选择对应图层，填写本次源坐标系后重新选取文件。")
            data = data.to_crs("EPSG:4326")
            data = cls._apply_coord_system_gdf(data, coord_system)
            if data.empty or not (data.geometry.is_valid & ~data.geometry.is_empty & data.geometry.notna()).all():
                raise ValueError("图层为空或含无效几何，请检查自相交、空几何等问题。")
            x0, y0, x1, y1 = data.total_bounds
            if not (-180 <= x0 <= x1 <= 180 and -90 <= y0 <= y1 <= 90):
                raise ValueError("坐标超出 WGS84 范围，请检查源坐标系。")
            if layer in {"boundary", "plots", "buildings", "landuse"} and not data.geom_type.isin(["Polygon", "MultiPolygon"]).all():
                raise ValueError("该图层需要面或多面几何。")
            if layer in {"roads", "rails"} and not data.geom_type.isin(["LineString", "MultiLineString"]).all():
                raise ValueError("该图层需要线或多线几何。")
            from src.core.building_schema import (
                deduplicate_dataframe_columns_case_insensitive,
                normalize_building_dataframe,
            )

            if layer == "buildings":
                data, _norm_report = normalize_building_dataframe(data)
            else:
                data, _norm_report = deduplicate_dataframe_columns_case_insensitive(
                    data, fold_building_aliases=False
                )
            normalized = staging / f"{layer}.geojson"
            data.to_file(normalized, driver="GeoJSON", index=False)
        except Exception as exc:
            raise ValueError(f"无法导入 {layer} 图层：{exc}") from exc
        return normalized

    # ═══════════════════════════════════════════════════════════════════
    # 7. Persistent Stage Bus (DuckDB ACID Table)
    # ═══════════════════════════════════════════════════════════════════

    def save_stage_bus_item(
        self,
        stage: str,
        key: str,
        value: Any,
        project_id: str | None = None,
    ) -> None:
        """Persist a stage bus output item in the project's DuckDB stage_bus table."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        stage_code = str(stage).strip()
        clean_key = str(key).strip()
        payload_str = json.dumps(value, ensure_ascii=False, default=str)
        now_ts = time.time()

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            conn.execute(
                """
                INSERT OR REPLACE INTO stage_bus (stage_code, key, payload_json, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                [stage_code, clean_key, payload_str, now_ts],
            )

        if proj_id == get_active_project_id():
            bus = dict(runtime_state.get("stage_bus") or {})
            bus[f"{stage_code}_{clean_key}"] = value
            set_state("stage_bus", bus)

    def load_stage_bus_all(self, project_id: str | None = None) -> dict[str, dict[str, Any]]:
        """Load all persisted stage_bus entries grouped by stage_code -> {key: value}."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            rows = conn.execute(
                "SELECT stage_code, key, payload_json FROM stage_bus ORDER BY stage_code, key"
            ).fetchall()

        grouped: dict[str, dict[str, Any]] = {}
        for sc, k, pjson in rows:
            try:
                val = json.loads(pjson)
            except Exception:
                val = pjson
            grouped.setdefault(str(sc), {})[str(k)] = val
        return grouped

    def load_stage_bus_flat(self, project_id: str | None = None) -> dict[str, Any]:
        """Load all persisted stage_bus entries as a flat '{stage_code}_{key}': value dict."""
        grouped = self.load_stage_bus_all(project_id=project_id)
        flat: dict[str, Any] = {}
        for sc, kv in grouped.items():
            for k, val in kv.items():
                flat[f"{sc}_{k}"] = val
        return flat

    def reset_stage_bus(self, project_id: str | None = None) -> None:
        """Clear all persisted stage_bus rows for the given project without touching data/rag_knowledge.json."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)
            conn.execute("DELETE FROM stage_bus").fetchall()
        if proj_id == get_active_project_id():
            set_state("stage_bus", {})

    def get_datav_payload(self, project_id: str | None = None) -> dict[str, Any]:
        """Compute fast sc-datav dashboard metrics directly in DuckDB."""
        proj_id = self._resolve_project_id(project_id)
        plock = self._get_project_lock(proj_id)
        with plock:
            self.ensure_project_initialized(proj_id)
            conn = self._get_connection(proj_id)

            from src.core.plot_observations import columns

            b_cols = columns(conn, "buildings")
            h = "source_height" if "source_height" in b_cols else "NULL::DOUBLE"
            f = "source_floor" if "source_floor" in b_cols else "NULL::DOUBLE"
            he_col = "COALESCE(CAST(height_estimated AS BOOLEAN), FALSE)" if "height_estimated" in b_cols else "FALSE"
            fe_col = "COALESCE(CAST(floor_estimated AS BOOLEAN), FALSE)" if "floor_estimated" in b_cols else "FALSE"
            b_row = self._fetch_one(conn, f"""
                SELECT
                    COUNT(*),
                    MAX({h}),
                    AVG({h}),
                    100.0 * AVG(CAST({h} >= 24 AS INT)),
                    COUNT({h}),
                    COUNT({f}),
                    SUM(CASE WHEN {he_col} THEN 1 ELSE 0 END),
                    SUM(CASE WHEN ({fe_col}) AND NOT ({he_col}) THEN 1 ELSE 0 END)
                FROM buildings
            """)
            boundary = self.get_boundary_area_m2(proj_id)
            boundary_ha = round(boundary / 10000.0, 1) if boundary is not None else None
            poi_cnt_row = self._fetch_one(conn, "SELECT COUNT(*) FROM poi")
            gvi_cnt_row = self._fetch_one(conn, "SELECT COUNT(*) FROM gvi")
            poi_rows = conn.execute("SELECT name, lon, lat FROM poi LIMIT 80").fetchall()
            lu_rows = conn.execute(
                "SELECT COALESCE(lu_type, '综合用地') AS t, COUNT(*) AS c FROM landuse GROUP BY t ORDER BY c DESC LIMIT 8"
            ).fetchall()
            h_rows = self._fetch_one(
                conn,
                "SELECT "
                "SUM(CASE WHEN height_m <= 7 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN height_m > 7 AND height_m <= 14 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN height_m > 14 AND height_m <= 24 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN height_m > 24 AND height_m <= 50 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN height_m > 50 THEN 1 ELSE 0 END) "
                f"FROM (SELECT {h} height_m FROM buildings WHERE {h} IS NOT NULL) heights",
            )
            labels = ["≤7m", "7–14m", "14–24m", "24–50m", ">50m"]
            return {
                "hud": {
                    "boundary_ha": boundary_ha,
                    "building_count": int(b_row[0]) if b_row else 0,
                    "poi_count": int(poi_cnt_row[0]) if poi_cnt_row else 0,
                    "gvi_count": int(gvi_cnt_row[0]) if gvi_cnt_row else 0,
                },
                "boundary_ha": boundary_ha,
                "building_count": int(b_row[0]) if b_row else 0,
                "poi_count": int(poi_cnt_row[0]) if poi_cnt_row else 0,
                "gvi_count": int(gvi_cnt_row[0]) if gvi_cnt_row else 0,
                "height_samples": int(b_row[4]) if b_row else 0,
                "floor_samples": int(b_row[5]) if b_row and b_row[5] is not None else 0,
                "estimated_height_count": int(b_row[6] or 0) if b_row else 0,
                "derived_floor_count": int(b_row[7] or 0) if b_row else 0,
                "missing_height_count": max(0, (int(b_row[0]) if b_row else 0) - (int(b_row[4]) if b_row else 0)),
                "max_height": round(float(b_row[1]), 1) if b_row and b_row[4] else None,
                "avg_height": round(float(b_row[2]), 1) if b_row and b_row[4] else None,
                "high_rise_ratio": round(float(b_row[3]), 1) if b_row and b_row[4] else None,
                "poi_list": [{"Name": str(r[0]), "Lng": float(r[1]), "Lat": float(r[2])} for r in poi_rows],
                "landuse_chart": [{"name": str(r[0]), "value": int(r[1])} for r in lu_rows],
                "height_chart": [
                    {"name": labels[i], "value": int(h_rows[i] or 0) if h_rows else 0}
                    for i in range(5)
                ] if b_row[4] else [],
            }

    @staticmethod
    def _extract_geojson_rings(geom_json: str | None) -> list[list[tuple[float, float]]]:
        """Extract outer polygon rings as [(lon, lat), ...] from GeoJSON string."""
        if not geom_json:
            return []
        try:
            geom = json.loads(geom_json) if isinstance(geom_json, str) else geom_json
        except Exception:
            return []
        if not isinstance(geom, dict):
            return []
        gtype = geom.get("type")
        coords = geom.get("coordinates")
        rings: list[list[tuple[float, float]]] = []
        if gtype == "Polygon" and isinstance(coords, list) and coords:
            ring = [(float(p[0]), float(p[1])) for p in coords[0] if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(ring) >= 3:
                rings.append(ring)
        elif gtype == "MultiPolygon" and isinstance(coords, list):
            for poly in coords:
                if isinstance(poly, list) and poly and isinstance(poly[0], list):
                    ring = [(float(p[0]), float(p[1])) for p in poly[0] if isinstance(p, (list, tuple)) and len(p) >= 2]
                    if len(ring) >= 3:
                        rings.append(ring)
        return rings

    @staticmethod
    def _extract_geojson_lines(geom_json: str | None) -> list[list[tuple[float, float]]]:
        """Extract line strings as [[(lon, lat), ...], ...] from GeoJSON string."""
        if not geom_json:
            return []
        try:
            geom = json.loads(geom_json) if isinstance(geom_json, str) else geom_json
        except Exception:
            return []
        if not isinstance(geom, dict):
            return []
        gtype = geom.get("type")
        coords = geom.get("coordinates")
        lines: list[list[tuple[float, float]]] = []
        if gtype == "LineString" and isinstance(coords, list):
            pts = [(float(p[0]), float(p[1])) for p in coords if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(pts) >= 2:
                lines.append(pts)
        elif gtype == "MultiLineString" and isinstance(coords, list):
            for seg in coords:
                if isinstance(seg, list):
                    pts = [(float(p[0]), float(p[1])) for p in seg if isinstance(p, (list, tuple)) and len(p) >= 2]
                    if len(pts) >= 2:
                        lines.append(pts)
        return lines

    def get_white_model_scene(
        self,
        *,
        project_id: str | None = None,
        scope: str = "all",
        plot_id: str | int | None = None,
        plot_name: str | None = None,
        bbox: list[float] | tuple[float, float, float, float] | None = None,
        context_pad_ratio: float | None = None,
        max_buildings: int = 8000,
        include_osm_context: bool = True,
    ) -> dict[str, Any]:
        """Query DuckDB spatial tables to assemble a white-model & 2D plan scene.

        Supports:
          - scope='all': full study boundary
          - scope='plot': zoom to a matched plot with surrounding urban context
          - scope='bbox': zoom to a user-selected [min_lon, min_lat, max_lon, max_lat] rectangle
        """
        proj_id = self._resolve_project_id(project_id)
        self.ensure_project_initialized(proj_id)
        plock = self._get_project_lock(proj_id)

        with plock:
            conn = self._get_connection(proj_id)

            # The same pre-masked render tables as the map, never joined back into diagnostics.
            def display_layer(layer: str) -> str:
                fused = "fused_mvt_" + layer
                if include_osm_context and self._table_exists(conn, fused) and conn.execute(
                    f"SELECT 1 FROM {fused} WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) LIMIT 1"
                ).fetchone():
                    return fused
                return layer

            b_table = display_layer("buildings")
            r_table = display_layer("roads")
            w_table = display_layer("water")

            # 1. Study boundary & overall extent
            boundary_rings: list[list[tuple[float, float]]] = []
            boundary_bbox: tuple[float, float, float, float] | None = None
            if self._table_exists(conn, "boundary"):
                b_rows = conn.execute(
                    "SELECT min_lon, min_lat, max_lon, max_lat, ST_AsGeoJSON(geom) FROM boundary "
                    "WHERE geom IS NOT NULL ORDER BY min_lon, min_lat, max_lon, max_lat, ST_AsWKB(geom)"
                ).fetchall()
                b_lons: list[float] = []
                b_lats: list[float] = []
                for row in b_rows:
                    if row[0] is not None and row[2] is not None:
                        b_lons.extend([float(row[0]), float(row[2])])
                        b_lats.extend([float(row[1]), float(row[3])])
                    boundary_rings.extend(self._extract_geojson_rings(row[4]))
                if b_lons and b_lats:
                    boundary_bbox = (min(b_lons), min(b_lats), max(b_lons), max(b_lats))

            # 2. Key plots with true polygon geometry building counts (intersecting vs centroid-inside)
            plots_list: list[dict[str, Any]] = []
            selected_plot_wkb: bytes | None = None
            plot_wkb_by_id: dict[str, bytes] = {}
            has_buildings = self._table_exists(conn, b_table)

            def _count_buildings_for_wkb(poly_wkb: bytes, p_box: list[float] | tuple[float, float, float, float]) -> tuple[int, int]:
                if not has_buildings or not poly_wkb:
                    return (0, 0)
                try:
                    row_cnt = conn.execute(
                        "SELECT "
                        "  COUNT(*) FILTER (WHERE ST_Intersects(geom, ST_GeomFromWKB(?))), "
                        "  COUNT(*) FILTER (WHERE ST_Covers(ST_GeomFromWKB(?), ST_Centroid(geom))) "
                        f"FROM {b_table} "
                        "WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) "
                        "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ?",
                        [poly_wkb, poly_wkb, p_box[0], p_box[2], p_box[1], p_box[3]],
                    ).fetchone()
                    return (int(row_cnt[0] or 0), int(row_cnt[1] or 0)) if row_cnt else (0, 0)
                except Exception:
                    row_cnt = conn.execute(
                        "SELECT "
                        "  COUNT(*) FILTER (WHERE ST_Intersects(ST_MakeValid(geom), ST_MakeValid(ST_GeomFromWKB(?)))), "
                        "  COUNT(*) FILTER (WHERE ST_Covers(ST_MakeValid(ST_GeomFromWKB(?)), ST_Centroid(geom))) "
                        f"FROM {b_table} "
                        "WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) "
                        "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ?",
                        [poly_wkb, poly_wkb, p_box[0], p_box[2], p_box[1], p_box[3]],
                    ).fetchone()
                    return (int(row_cnt[0] or 0), int(row_cnt[1] or 0)) if row_cnt else (0, 0)

            if self._table_exists(conn, "plots"):
                p_rows = conn.execute(
                    "SELECT plot_id, name, min_lon, min_lat, max_lon, max_lat, ST_AsGeoJSON(geom), ST_AsWKB(geom) "
                    "FROM plots WHERE geom IS NOT NULL ORDER BY plot_id, name, min_lon, min_lat, max_lon, max_lat, ST_AsWKB(geom)"
                ).fetchall()
                for row in p_rows:
                    pid_val = str(row[0])
                    pname = str(row[1] or f"地块 {pid_val}")
                    p_bbox = [float(row[2]), float(row[3]), float(row[4]), float(row[5])]
                    rings = self._extract_geojson_rings(row[6])
                    p_wkb = bytes(row[7]) if row[7] is not None else b""
                    if p_wkb:
                        plot_wkb_by_id[pid_val] = p_wkb
                    inter_cnt, centroid_cnt = _count_buildings_for_wkb(p_wkb, p_bbox)
                    try:
                        p_geojson = json.loads(row[6]) if row[6] else None
                    except Exception:
                        p_geojson = None
                    plots_list.append(
                        {
                            "plot_id": pid_val,
                            "name": pname,
                            "bbox": p_bbox,
                            "rings": rings,
                            "geojson": p_geojson,
                            "bldg_count": centroid_cnt,
                            "intersecting_count": inter_cnt,
                            "centroid_inside_count": centroid_cnt,
                        }
                    )

            # Fallback boundary bbox if boundary table was empty
            if boundary_bbox is None and plots_list:
                boundary_bbox = (
                    min(p["bbox"][0] for p in plots_list),
                    min(p["bbox"][1] for p in plots_list),
                    max(p["bbox"][2] for p in plots_list),
                    max(p["bbox"][3] for p in plots_list),
                )
            if boundary_bbox is None and has_buildings:
                ext = conn.execute(
                    f"SELECT MIN(min_lon), MIN(min_lat), MAX(max_lon), MAX(max_lat) FROM {b_table}"
                ).fetchone()
                if ext and ext[0] is not None and ext[2] is not None:
                    boundary_bbox = (float(ext[0]), float(ext[1]), float(ext[2]), float(ext[3]))
            bounds = geographic_extent(boundary_bbox) or geographic_extent(self.get_project_viewport(proj_id).get("bbox"))
            if not bounds:
                raise ValueError("当前工程没有有效空间范围，请先导入研究边界或地块。")
            boundary_bbox = tuple(bounds)

            # Never turn an invalid/stale selection into another plot or the full study area.
            eff_scope = (scope or "all").strip().lower()
            if eff_scope in ("custom", "rect"):
                eff_scope = "bbox"
            selected_plot = None
            focus_bbox = boundary_bbox
            if eff_scope == "bbox":
                selection = geographic_extent(bbox)
                if not selection or min(selection[2] - selection[0], selection[3] - selection[1]) < 1e-5:
                    raise ValueError("框选范围无效或过小，请重新框选。")
                if (selection[2] <= bounds[0] or selection[0] >= bounds[2]
                        or selection[3] <= bounds[1] or selection[1] >= bounds[3]):
                    raise ValueError("框选范围不在当前工程内，请重新框选。")
                focus_bbox = tuple(selection)
            elif eff_scope == "plot":
                key = str(plot_id).strip() if plot_id is not None else ""
                if match := re.fullmatch(r"(?:plot_)?([0-9]+)", key):
                    key = str(int(match.group(1)))
                name = str(plot_name or "").strip()
                matches = [p for p in plots_list if (key or name) and (not key or p["plot_id"] == key)
                           and (not name or p["name"].strip() == name)]
                if len(matches) != 1 or not geographic_extent(matches[0]["bbox"]):
                    raise ValueError("当前工程无法唯一匹配所选地块，请刷新后重选。")
                selected_plot = matches[0]
                selected_plot_wkb = plot_wkb_by_id.get(selected_plot["plot_id"])
                focus_bbox = tuple(selected_plot["bbox"])
            elif eff_scope != "all":
                raise ValueError("不支持的白模范围，请重新选择。")

            # 3b. Compute true polygon planning metrics for the active scope (independent of camera viewport)
            scope_intersecting_count = 0
            scope_centroid_inside_count = 0
            if eff_scope == "plot" and selected_plot is not None:
                scope_intersecting_count = int(selected_plot.get("intersecting_count") or 0)
                scope_centroid_inside_count = int(selected_plot.get("centroid_inside_count") or 0)
            elif has_buildings:
                if eff_scope == "bbox":
                    box_row = conn.execute(
                        "SELECT "
                        "  COUNT(*) FILTER (WHERE ST_Intersects(geom, ST_MakeEnvelope(?, ?, ?, ?))), "
                        "  COUNT(*) FILTER (WHERE ST_Covers(ST_MakeEnvelope(?, ?, ?, ?), ST_Centroid(geom))) "
                        f"FROM {b_table} "
                        "WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom) "
                        "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ?",
                        [
                            focus_bbox[0], focus_bbox[1], focus_bbox[2], focus_bbox[3],
                            focus_bbox[0], focus_bbox[1], focus_bbox[2], focus_bbox[3],
                            focus_bbox[0], focus_bbox[2], focus_bbox[1], focus_bbox[3],
                        ],
                    ).fetchone()
                    if box_row:
                        scope_intersecting_count = int(box_row[0] or 0)
                        scope_centroid_inside_count = int(box_row[1] or 0)
                elif boundary_rings and self._table_exists(conn, "boundary"):
                    bnd_row = conn.execute(
                        "SELECT "
                        "  COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM boundary bnd WHERE bnd.geom IS NOT NULL AND ST_Intersects(b.geom, bnd.geom))), "
                        "  COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM boundary bnd WHERE bnd.geom IS NOT NULL AND ST_Covers(bnd.geom, ST_Centroid(b.geom)))) "
                        f"FROM {b_table} b "
                        "WHERE b.geom IS NOT NULL AND NOT ST_IsEmpty(b.geom) "
                        "  AND b.max_lon >= ? AND b.min_lon <= ? AND b.max_lat >= ? AND b.min_lat <= ?",
                        [boundary_bbox[0], boundary_bbox[2], boundary_bbox[1], boundary_bbox[3]],
                    ).fetchone()
                    if bnd_row:
                        scope_intersecting_count = int(bnd_row[0] or 0)
                        scope_centroid_inside_count = int(bnd_row[1] or 0)
                else:
                    all_row = conn.execute(
                        f"SELECT COUNT(*) FROM {b_table} WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)"
                    ).fetchone()
                    cnt_all = int(all_row[0] or 0) if all_row else 0
                    scope_intersecting_count = cnt_all
                    scope_centroid_inside_count = cnt_all

            # 4. Expand query bbox generously so rotated 3D & wide 4:3 frames have seamless urban context edge-to-edge
            pad_ratio = (
                float(context_pad_ratio)
                if context_pad_ratio is not None
                else _CONTEXT_PAD_RATIO.get(eff_scope, _CONTEXT_PAD_RATIO["all"])
            )
            if not math.isfinite(pad_ratio) or not 0 <= pad_ratio <= 8:
                raise ValueError("白模周边扩展比例无效。")
            span_x = max(focus_bbox[2] - focus_bbox[0], 0.0008)
            span_y = max(focus_bbox[3] - focus_bbox[1], 0.0008)
            q_bbox = (
                focus_bbox[0] - span_x * pad_ratio,
                focus_bbox[1] - span_y * pad_ratio,
                focus_bbox[2] + span_x * pad_ratio,
                focus_bbox[3] + span_y * pad_ratio,
            )

            # 5. Query buildings overlapping query_bbox (ordered so true focus buildings & landmarks never drop)
            buildings: list[dict[str, Any]] = []
            if has_buildings:
                if selected_plot_wkb:
                    bldg_rows = conn.execute(
                        "SELECT bldg_id, COALESCE(floor, 3), COALESCE(height_m, 10.5), "
                        "COALESCE(is_historical, FALSE), COALESCE(prop_style, 'normal'), "
                        "ST_AsGeoJSON(geom) "
                        f"FROM {b_table} "
                        "WHERE geom IS NOT NULL "
                        "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ? "
                        "ORDER BY (max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ? "
                        "          AND ST_Intersects(geom, ST_GeomFromWKB(?))) DESC, "
                        "COALESCE(footprint_m2, 0) DESC, bldg_id, ST_AsWKB(geom), "
                        "floor, height_m, is_historical, prop_style LIMIT ?",
                        [q_bbox[0], q_bbox[2], q_bbox[1], q_bbox[3],
                         focus_bbox[0], focus_bbox[2], focus_bbox[1], focus_bbox[3],
                         selected_plot_wkb, int(max_buildings)],
                    ).fetchall()
                else:
                    bldg_rows = conn.execute(
                        "SELECT bldg_id, COALESCE(floor, 3), COALESCE(height_m, 10.5), "
                        "COALESCE(is_historical, FALSE), COALESCE(prop_style, 'normal'), "
                        "ST_AsGeoJSON(geom) "
                        f"FROM {b_table} "
                        "WHERE geom IS NOT NULL "
                        "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ? "
                        "ORDER BY (max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ?) DESC, "
                        "COALESCE(footprint_m2, 0) DESC, bldg_id, ST_AsWKB(geom), "
                        "floor, height_m, is_historical, prop_style LIMIT ?",
                        [q_bbox[0], q_bbox[2], q_bbox[1], q_bbox[3],
                         focus_bbox[0], focus_bbox[2], focus_bbox[1], focus_bbox[3], int(max_buildings)],
                    ).fetchall()
                for row in bldg_rows:
                    rings = self._extract_geojson_rings(row[5])
                    if not rings:
                        continue
                    floors = max(1, int(round(float(row[1] or 3))))
                    height_m = float(row[2] or (floors * 3.5))
                    if height_m <= 0.5:
                        height_m = floors * 3.5
                    is_hist = bool(row[3])
                    prop_style = str(row[4] or "normal")
                    for ring in rings:
                        cx = sum(pt[0] for pt in ring) / len(ring)
                        cy = sum(pt[1] for pt in ring) / len(ring)
                        buildings.append(
                            {
                                "building_id": str(row[0]),
                                "footprint": ring,
                                "floors": floors,
                                "height_m": height_m,
                                "is_historical": is_hist,
                                "prop_style": prop_style,
                                "centroid": (cx, cy),
                            }
                        )

            # 6. Query roads overlapping query_bbox
            roads: list[dict[str, Any]] = []
            if self._table_exists(conn, r_table):
                r_rows = conn.execute(
                    "SELECT COALESCE(fclass, ''), COALESCE(level, 3), ST_AsGeoJSON(geom) "
                    f"FROM {r_table} "
                    "WHERE geom IS NOT NULL "
                    "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ? "
                    "ORDER BY ST_AsWKB(geom), fclass, level LIMIT 4000",
                    [q_bbox[0], q_bbox[2], q_bbox[1], q_bbox[3]],
                ).fetchall()
                for row in r_rows:
                    lines = self._extract_geojson_lines(row[2])
                    if lines:
                        roads.append(
                            {
                                "fclass": str(row[0] or ""),
                                "level": int(row[1] or 3),
                                "lines": lines,
                            }
                        )

            # 7. Query water bodies overlapping query_bbox
            water: list[dict[str, Any]] = []
            if self._table_exists(conn, w_table):
                w_rows = conn.execute(
                    "SELECT COALESCE(fclass, ''), ST_AsGeoJSON(geom) "
                    f"FROM {w_table} "
                    "WHERE geom IS NOT NULL "
                    "  AND max_lon >= ? AND min_lon <= ? AND max_lat >= ? AND min_lat <= ? "
                    "ORDER BY ST_AsWKB(geom), fclass LIMIT 1000",
                    [q_bbox[0], q_bbox[2], q_bbox[1], q_bbox[3]],
                ).fetchall()
                for row in w_rows:
                    rings = self._extract_geojson_rings(row[1])
                    if rings:
                        water.append({"fclass": str(row[0] or ""), "rings": rings})

            return {
                "project_id": proj_id,
                "scope": eff_scope,
                "include_osm_context": include_osm_context,
                "source": {
                    "buildings": b_table if buildings else None,
                    "roads": r_table if roads else None,
                    "water": w_table if water else None,
                    "boundary": "boundary" if boundary_rings else None,
                },
                "boundary_bbox": list(boundary_bbox),
                "focus_bbox": list(focus_bbox),
                "query_bbox": list(q_bbox),
                "boundary_rings": boundary_rings,
                "selected_plot": selected_plot,
                "scope_metrics": {
                    "intersecting_count": scope_intersecting_count,
                    "centroid_inside_count": scope_centroid_inside_count,
                },
                "plots": plots_list,
                "buildings": buildings,
                "roads": roads,
                "water": water,
            }


_ENGINE_SINGLETON: SpatialEngineV2 | None = None
_SINGLETON_LOCK = threading.RLock()


def get_spatial_engine_v2() -> SpatialEngineV2:
    """Return the thread-safe global SpatialEngineV2 singleton instance."""
    global _ENGINE_SINGLETON
    with _SINGLETON_LOCK:
        if _ENGINE_SINGLETON is None:
            _ENGINE_SINGLETON = SpatialEngineV2()
        return _ENGINE_SINGLETON
