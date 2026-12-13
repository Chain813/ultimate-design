"""Engine A1: GlobalBuildingAtlas (Zhu et al., 2025, ESSD) cloud-native 3D building extraction.

Queries individual LoD1 building footprints + 3m-accuracy satellite heights (`height`) + uncertainty
variance (`var`) over any bounding box in China (all 34 provinces, cities, counties & towns) via
HTTP Range requests against Source Cooperative GeoParquet tiles using already-bundled `pyarrow`
and `requests` — zero GPU, zero new packages, ~2-6 MB transferred per site.

Citation:
  Zhu, X. X. et al. (2025). GlobalBuildingAtlas: An Open Global and Complete Dataset of Building
  Polygons, Heights and LoD1 3D Models. Earth System Science Data (ESSD). CC BY-NC 4.0.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import io
import json
import logging
import math
from pathlib import Path
import time
from typing import Any

import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests
from shapely import from_wkb
from shapely.geometry import box as shapely_box, mapping as shapely_mapping

from src.config.paths import get_writable_gis_downloads_dir

logger = logging.getLogger("ultimateDESIGN.gba_buildings")

GBA_BASE_URL = "https://data.source.coop/tge-labs/globalbuildingatlas-lod1"
GBA_LICENSE = "CC-BY-NC-4.0"
GBA_DATA_YEAR = "2025"
GBA_CITATION = (
    "Zhu et al. (2025), GlobalBuildingAtlas: An Open Global and Complete Dataset of "
    "Building Polygons, Heights and LoD1 3D Models, Earth System Science Data (ESSD), CC BY-NC 4.0"
)
USER_AGENT = "UltimateDESIGN-GBAExtractor/7.2"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_lon_5deg(lon_deg: int) -> str:
    prefix = "e" if lon_deg >= 0 else "w"
    return f"{prefix}{abs(int(lon_deg)):03d}"


def _fmt_lat_5deg(lat_deg: int) -> str:
    prefix = "n" if lat_deg >= 0 else "s"
    return f"{prefix}{abs(int(lat_deg)):02d}"


def gba_tile_names_for_bbox(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
) -> list[str]:
    """Compute deterministic 5°x5° GlobalBuildingAtlas LoD1 Parquet filenames overlapping a WGS-84 bbox.

    Naming convention on Source Cooperative (`tge-labs/globalbuildingatlas-lod1`):
      `{lon_w}_{lat_n}_{lon_e}_{lat_s}.parquet` (e.g. `e125_n45_e130_n40.parquet` for Changchun).
    """
    w0 = int(math.floor(float(min_lon) / 5.0)) * 5
    w1 = max(w0, int(math.floor((float(max_lon) - 1e-9) / 5.0)) * 5)
    s0 = int(math.floor(float(min_lat) / 5.0)) * 5
    s1 = max(s0, int(math.floor((float(max_lat) - 1e-9) / 5.0)) * 5)

    names: list[str] = []
    for w in range(w0, w1 + 1, 5):
        e = w + 5
        for s in range(s0, s1 + 1, 5):
            n = s + 5
            names.append(f"{_fmt_lon_5deg(w)}_{_fmt_lat_5deg(n)}_{_fmt_lon_5deg(e)}_{_fmt_lat_5deg(s)}.parquet")
    return names


class _HttpRangeFile(io.RawIOBase):
    """Seekable HTTP Range stream enabling PyArrow Parquet footer + row-group pruning without full download."""

    def __init__(
        self,
        url: str,
        *,
        session: requests.Session,
        timeout_sec: int = 30,
        max_retries: int = 3,
        check_cancelled: Callable[[], None] | None = None,
    ) -> None:
        self.url = url
        self.session = session
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.check_cancelled = check_cancelled
        self.pos = 0
        self.bytes_fetched = 0
        self.request_count = 0

        if self.check_cancelled:
            self.check_cancelled()
        self.size = self._probe_size()

    def _sleep_cancelable(self, seconds: float) -> None:
        end_t = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end_t:
            if self.check_cancelled:
                self.check_cancelled()
            time.sleep(min(0.1, max(0.01, end_t - time.monotonic())))

    def _probe_size(self) -> int:
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            if self.check_cancelled:
                self.check_cancelled()
            try:
                resp = self.session.head(
                    self.url,
                    headers={"Accept-Encoding": "identity"},
                    timeout=(12, self.timeout_sec),
                    allow_redirects=True,
                )
                if resp.status_code == 404:
                    raise FileNotFoundError(f"GBA tile not found (404): {self.url}")
                if resp.status_code in (400, 401, 403):
                    resp.raise_for_status()
                if resp.status_code == 200:
                    clen = resp.headers.get("Content-Length")
                    if clen and clen.isdigit():
                        return int(clen)
                # Fallback to 1-byte Range GET when HEAD returns 405 or omits Content-Length
                rget = self.session.get(
                    self.url,
                    headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"},
                    timeout=(12, self.timeout_sec),
                    allow_redirects=True,
                )
                if rget.status_code == 404:
                    raise FileNotFoundError(f"GBA tile not found (404): {self.url}")
                if rget.status_code in (400, 401, 403, 416):
                    rget.raise_for_status()
                cr = rget.headers.get("Content-Range", "")
                if "/" in cr and cr.rsplit("/", 1)[-1].isdigit():
                    return int(cr.rsplit("/", 1)[-1])
                clen2 = rget.headers.get("Content-Length")
                if rget.status_code == 200 and clen2 and clen2.isdigit():
                    return int(clen2)
                raise RuntimeError(f"GBA 远端瓦片未返回有效 Content-Length/Content-Range：{self.url}")
            except FileNotFoundError:
                raise
            except requests.HTTPError as exc:
                code = exc.response.status_code if exc.response is not None else 0
                if code in (400, 401, 403, 404, 416):
                    raise
                last_err = exc
            except Exception as exc:
                if exc.__class__.__name__ == "JobCancelledError":
                    raise
                last_err = exc
            if attempt < self.max_retries:
                self._sleep_cancelable(min(3.0, 0.8 * attempt))
        raise RuntimeError(f"探测 GlobalBuildingAtlas 瓦片大小失败：{last_err}")

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            self.pos = int(offset)
        elif whence == io.SEEK_CUR:
            self.pos += int(offset)
        elif whence == io.SEEK_END:
            self.pos = self.size + int(offset)
        else:
            raise ValueError(f"Unsupported seek whence: {whence}")
        self.pos = max(0, min(self.size, self.pos))
        return self.pos

    def readinto(self, b: bytearray | memoryview) -> int:
        if self.pos >= self.size:
            return 0
        n_req = len(b)
        if n_req <= 0:
            return 0
        end = min(self.size - 1, self.pos + n_req - 1)
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            if self.check_cancelled:
                self.check_cancelled()
            try:
                resp = self.session.get(
                    self.url,
                    headers={"Range": f"bytes={self.pos}-{end}", "Accept-Encoding": "identity"},
                    timeout=(12, self.timeout_sec),
                )
                if resp.status_code in (400, 401, 403, 404, 416):
                    resp.raise_for_status()
                resp.raise_for_status()
                if resp.status_code == 206:
                    data = resp.content
                elif resp.status_code == 200 and self.pos == 0:
                    data = resp.content[:n_req]
                else:
                    raise OSError(f"远端服务器未遵循 HTTP Range (206)，返回状态码 {resp.status_code}")
                if len(data) > n_req:
                    data = data[:n_req]
                got = len(data)
                if got == 0:
                    return 0
                b[:got] = data
                self.pos += got
                self.bytes_fetched += got
                self.request_count += 1
                return got
            except requests.HTTPError as exc:
                code = exc.response.status_code if exc.response is not None else 0
                if code in (400, 401, 403, 404, 416):
                    raise
                last_err = exc
                if attempt < self.max_retries:
                    self._sleep_cancelable(min(4.0, 1.0 * attempt))
            except Exception as exc:
                if exc.__class__.__name__ == "JobCancelledError":
                    raise
                last_err = exc
                if attempt < self.max_retries:
                    self._sleep_cancelable(min(4.0, 1.0 * attempt))
        raise RuntimeError(f"HTTP Range 读取 GlobalBuildingAtlas 失败：{last_err}")


def _confidence_from_variance(var_val: Any) -> float:
    """Convert GBA height variance (m^2) into a 0.35-0.95 intuitive confidence score."""
    try:
        v = float(var_val)
        if not math.isfinite(v) or v < 0:
            return 0.65
        sigma = math.sqrt(v)
        # Typical GBA RMSE is ~2.5-5 m -> maps cleanly into [0.50, 0.92]
        return round(max(0.35, min(0.95, 1.0 / (1.0 + sigma / 10.0))), 3)
    except (TypeError, ValueError):
        return 0.65


def query_gba_buildings_for_bbox(
    bbox: tuple[float, float, float, float],
    *,
    floor_height_m: float = 3.2,
    max_buildings: int = 50000,
    max_span_deg: float = 0.25,
    base_url: str = GBA_BASE_URL,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Query GlobalBuildingAtlas 2025 LoD1 building footprints + heights for a WGS-84 bbox.

    Returns a dictionary containing a GeoJSON FeatureCollection (`geojson`), summary statistics,
    and network transfer metrics (`bytes_fetched`, `tiles_queried`).
    """
    min_lon, min_lat, max_lon, max_lat = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError("查询范围坐标无效（min_lon 须小于 max_lon，min_lat 须小于 max_lat）。")
    if (max_lon - min_lon) > max_span_deg or (max_lat - min_lat) > max_span_deg:
        raise ValueError(
            f"单次在线遥感建筑提取范围过大（>{max_span_deg:.2f}° 约 25 km），请缩小红线或缓冲半径后重试。"
        )
    fh = max(2.4, min(5.0, float(floor_height_m or 3.2)))
    tile_names = gba_tile_names_for_bbox(min_lon, min_lat, max_lon, max_lat)
    clip_poly = shapely_box(min_lon, min_lat, max_lon, max_lat)

    features: list[dict[str, Any]] = []
    total_bytes_fetched = 0
    total_reqs = 0
    tiles_hit: list[str] = []
    t0 = time.monotonic()

    with requests.Session() as sess:
        sess.headers.update({"User-Agent": USER_AGENT})
        for t_idx, tname in enumerate(tile_names, start=1):
            if len(features) >= max_buildings:
                break
            if check_cancelled:
                check_cancelled()
            url = f"{base_url.rstrip('/')}/{tname}"
            base_pct = int(((t_idx - 1) / max(1, len(tile_names))) * 85)
            if progress_cb:
                progress_cb(max(5, base_pct + 5), f"正在读取 GlobalBuildingAtlas (2025) 索引 {tname}…")

            try:
                hf = _HttpRangeFile(url, session=sess, check_cancelled=check_cancelled)
            except FileNotFoundError:
                logger.info("GBA tile %s not present (likely ocean/unmapped); skipping.", tname)
                continue

            pf = pq.ParquetFile(hf)
            rg0 = pf.metadata.row_group(0) if pf.num_row_groups > 0 else None
            col_map = {rg0.column(i).path_in_schema: i for i in range(rg0.num_columns)} if rg0 else {}

            matching_rgs: list[int] = []
            for rg_i in range(pf.num_row_groups):
                rg = pf.metadata.row_group(rg_i)
                if all(k in col_map for k in ("bbox.xmin", "bbox.xmax", "bbox.ymin", "bbox.ymax")):
                    st_xmin = rg.column(col_map["bbox.xmin"]).statistics
                    st_xmax = rg.column(col_map["bbox.xmax"]).statistics
                    st_ymin = rg.column(col_map["bbox.ymin"]).statistics
                    st_ymax = rg.column(col_map["bbox.ymax"]).statistics
                    if (
                        st_xmin
                        and st_xmax
                        and st_ymin
                        and st_ymax
                        and st_xmin.has_min_max
                        and st_xmax.has_min_max
                        and st_ymin.has_min_max
                        and st_ymax.has_min_max
                    ):
                        if (
                            st_xmin.min > max_lon
                            or st_xmax.max < min_lon
                            or st_ymin.min > max_lat
                            or st_ymax.max < min_lat
                        ):
                            continue
                matching_rgs.append(rg_i)

            if not matching_rgs:
                total_bytes_fetched += hf.bytes_fetched
                total_reqs += hf.request_count
                continue

            tiles_hit.append(tname)
            avail_names = set(pf.schema_arrow.names)
            read_cols = [c for c in ("id", "height", "var", "source", "bbox", "geometry") if c in avail_names]

            # Read matching row groups in small chunks so cancellation and progress stay responsive
            for chunk_idx, rg_i in enumerate(matching_rgs, start=1):
                if check_cancelled:
                    check_cancelled()
                if progress_cb:
                    sub_pct = base_pct + 10 + int((chunk_idx / max(1, len(matching_rgs))) * (75 / max(1, len(tile_names))))
                    progress_cb(
                        min(92, sub_pct),
                        f"正在裁剪拉取 {tname} 命中分块 {chunk_idx}/{len(matching_rgs)}（已提取 {len(features):,} 栋）…",
                    )
                tbl = pf.read_row_group(rg_i, columns=read_cols)
                if "bbox" in tbl.column_names:
                    b_col = tbl["bbox"]
                    mask = pc.and_(
                        pc.and_(
                            pc.less_equal(pc.struct_field(b_col, "xmin"), max_lon),
                            pc.greater_equal(pc.struct_field(b_col, "xmax"), min_lon),
                        ),
                        pc.and_(
                            pc.less_equal(pc.struct_field(b_col, "ymin"), max_lat),
                            pc.greater_equal(pc.struct_field(b_col, "ymax"), min_lat),
                        ),
                    )
                    tbl = tbl.filter(mask)
                if tbl.num_rows == 0:
                    continue

                geom_list = tbl["geometry"].to_pylist()
                h_list = tbl["height"].to_pylist() if "height" in tbl.column_names else [None] * len(geom_list)
                var_list = tbl["var"].to_pylist() if "var" in tbl.column_names else [None] * len(geom_list)
                src_list = tbl["source"].to_pylist() if "source" in tbl.column_names else ["gba"] * len(geom_list)
                id_list = tbl["id"].to_pylist() if "id" in tbl.column_names else [None] * len(geom_list)

                for raw_g, raw_h, raw_v, raw_s, raw_id in zip(geom_list, h_list, var_list, src_list, id_list):
                    if len(features) >= max_buildings:
                        break
                    if not raw_g:
                        continue
                    try:
                        geom = from_wkb(raw_g) if isinstance(raw_g, (bytes, bytearray, memoryview)) else None
                        if geom is None or geom.is_empty:
                            continue
                        if not geom.is_valid:
                            geom = geom.buffer(0)
                        if geom.is_empty or not geom.intersects(clip_poly):
                            continue
                    except Exception:
                        continue
                    if geom.geom_type not in ("Polygon", "MultiPolygon"):
                        continue

                    # GBA uses negative/sentinel (-999) for invalid heights
                    h_valid = False
                    h_val = 12.0
                    try:
                        hf_raw = float(raw_h)
                        if math.isfinite(hf_raw) and 1.5 <= hf_raw <= 600.0:
                            h_val = round(hf_raw, 2)
                            h_valid = True
                    except (TypeError, ValueError):
                        pass

                    var_clean: float | None = None
                    try:
                        if raw_v is not None:
                            vf = float(raw_v)
                            if math.isfinite(vf) and vf >= 0.0:
                                var_clean = round(vf, 3)
                    except (TypeError, ValueError):
                        pass

                    floor_est = max(1, int(round(h_val / fh)))
                    conf = _confidence_from_variance(var_clean) if h_valid else 0.35
                    features.append({
                        "type": "Feature",
                        "properties": {
                            "bldg_id": len(features) + 1,
                            "gba_id": str(raw_id or ""),
                            "height_m": h_val,
                            "Height": h_val,
                            "floor": floor_est,
                            "Floor": floor_est,
                            "height_estimated": not h_valid,
                            "height_method": "gba_2025_lod1" if h_valid else "default_fallback",
                            "height_confidence": conf,
                            "height_var": var_clean,
                            "gba_footprint_source": str(raw_s or ""),
                            "data_source": "gba_2025",
                            "data_year": GBA_DATA_YEAR,
                            "source_citation": GBA_CITATION,
                        },
                        "geometry": shapely_mapping(geom),
                    })
                if len(features) >= max_buildings:
                    break

            total_bytes_fetched += hf.bytes_fetched
            total_reqs += hf.request_count

    heights = [float(f["properties"]["height_m"]) for f in features]
    valid_h_cnt = sum(1 for f in features if not f["properties"]["height_estimated"])
    floors = [int(f["properties"]["floor"]) for f in features]
    elapsed = time.monotonic() - t0

    summary = {
        "building_count": len(features),
        "valid_height_count": valid_h_cnt,
        "valid_height_ratio": round(valid_h_cnt / max(1, len(features)), 4),
        "mean_height_m": round(sum(heights) / len(heights), 2) if heights else 0.0,
        "max_height_m": round(max(heights), 2) if heights else 0.0,
        "mean_floor": round(sum(floors) / len(floors), 2) if floors else 0.0,
        "max_floor": max(floors) if floors else 0,
        "floor_height_m": fh,
        "bbox": [round(min_lon, 6), round(min_lat, 6), round(max_lon, 6), round(max_lat, 6)],
        "tiles_queried": tiles_hit or tile_names,
        "bytes_fetched": total_bytes_fetched,
        "mb_fetched": round(total_bytes_fetched / (1024 * 1024), 2),
        "http_requests": total_reqs,
        "elapsed_sec": round(elapsed, 2),
        "truncated": len(features) >= max_buildings,
        "data_year": GBA_DATA_YEAR,
        "license": GBA_LICENSE,
        "citation": GBA_CITATION,
        "extracted_at": _utc_now_iso(),
    }

    if progress_cb:
        progress_cb(
            96,
            f"GlobalBuildingAtlas 2025 提取完成：{len(features):,} 栋（均高 {summary['mean_height_m']} m，流量 {summary['mb_fetched']} MB）",
        )

    return {
        "status": "ok",
        "summary": summary,
        "geojson": {
            "type": "FeatureCollection",
            "metadata": summary,
            "features": features,
        },
    }


def save_gba_extraction(
    result: dict[str, Any],
    *,
    tag: str = "site",
    download_root: Path | None = None,
) -> Path:
    """Persist extracted GBA 2025 building GeoJSON under writable user downloads directory."""
    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    out_dir = root / "gba_2025"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_tag = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in str(tag or "site"))[:40]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"gba2025_buildings_{safe_tag}_{stamp}.geojson"
    out_path.write_text(json.dumps(result["geojson"], ensure_ascii=False), encoding="utf-8")
    return out_path
