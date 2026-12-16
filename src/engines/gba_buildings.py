"""Engine A1: GlobalBuildingAtlas (Zhu et al., 2025, ESSD) cloud-native 3D building extraction.

Queries individual LoD1 building footprints + satellite heights (`height`, 3 m height-raster
pixel spacing; paper LoD1 RMSE 5.5 m global / 5.9 m Asia) + uncertainty variance (`var`) over
any bounding box in China (all 34 provinces, cities, counties & towns) via strict HTTP Range
(206 Partial Content) streaming requests against Source Cooperative GeoParquet tiles using
already-bundled `pyarrow` and `requests` — zero GPU, zero new packages, ~2-6 MB transferred per site.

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
import os
from pathlib import Path
import re
import time
from typing import Any

import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests
from shapely import from_wkb
from shapely.geometry import box as shapely_box, mapping as shapely_mapping

from src.config.paths import get_writable_gis_downloads_dir

logger = logging.getLogger("ultimateDESIGN.gba_buildings")

_DEFAULT_GBA_UPSTREAM_URL = "https://data.source.coop/tge-labs/globalbuildingatlas-lod1"
GBA_BASE_URL = _DEFAULT_GBA_UPSTREAM_URL
DEFAULT_CN_GBA_BASE_URL = ""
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


_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)
_DEFAULT_MAX_RANGE_BYTES = 32 * 1024 * 1024  # 32 MiB safety cap per single HTTP Range read
_STREAM_CHUNK_BYTES = 64 * 1024  # 64 KiB streaming read chunk


class RangeNotSupportedError(OSError):
    """Raised when an upstream server ignores HTTP Range (e.g. returns 200 instead of 206)."""


class InvalidRangeResponseError(OSError):
    """Raised when a 206 Partial Content response has invalid/mismatched headers or excess length."""


class TruncatedRangeResponseError(OSError):
    """Raised when a 206 Partial Content stream ends before delivering the promised byte range."""


def _parse_content_range(header: str | None) -> tuple[int, int, int | None] | None:
    """Strictly parse an HTTP `Content-Range: bytes start-end/total` header."""
    m = _CONTENT_RANGE_RE.match(str(header or "").strip())
    if not m:
        return None
    start = int(m.group(1))
    end = int(m.group(2))
    total_raw = m.group(3)
    total = None if total_raw == "*" else int(total_raw)
    if start > end:
        return None
    if total is not None and (total <= 0 or end >= total):
        return None
    return start, end, total


def _validate_identity_encoding(resp: requests.Response) -> None:
    enc = str(resp.headers.get("Content-Encoding") or "").strip().lower()
    if enc and enc != "identity":
        raise InvalidRangeResponseError(
            f"远端服务器对 Range 响应返回了非 identity 压缩编码 ({enc})，无法安全按字节偏移切片。"
        )


def _validate_content_length(resp: requests.Response, expected_len: int) -> None:
    raw_cl = resp.headers.get("Content-Length")
    if raw_cl is None or not str(raw_cl).strip():
        return
    s = str(raw_cl).strip()
    if not s.isdigit():
        raise InvalidRangeResponseError(f"远端 Range 响应 Content-Length 非法：{s}")
    cl = int(s)
    if cl != expected_len:
        raise InvalidRangeResponseError(
            f"远端 Range 响应 Content-Length ({cl} B) 与请求字节数 ({expected_len} B) 不一致。"
        )


class _HttpRangeFile(io.RawIOBase):
    """Seekable HTTP Range stream enabling PyArrow Parquet footer + row-group pruning without full download.

    Safety guarantees:
      - Always uses `stream=True` and strictly requires HTTP 206 Partial Content on Range GETs.
      - Rejects rogue HTTP 200 responses immediately without buffering or draining the tile body.
      - Strictly validates `Content-Range`, `Content-Length`, and `Content-Encoding`.
      - Streams bounded chunks with per-chunk cancellation checks and exact actual-wire byte accounting.
      - Uses finite retries for transient errors (network/5xx/truncated streams) and fails fast on
        non-retryable protocol/auth/range errors.
    """

    def __init__(
        self,
        url: str,
        *,
        session: requests.Session,
        timeout_sec: int = 30,
        max_retries: int = 3,
        max_range_bytes: int = _DEFAULT_MAX_RANGE_BYTES,
        check_cancelled: Callable[[], None] | None = None,
    ) -> None:
        self.url = url
        self.session = session
        self.timeout_sec = timeout_sec
        self.max_retries = max(1, int(max_retries))
        self.max_range_bytes = max(1024, int(max_range_bytes))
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

    def _read_bounded_stream(self, resp: requests.Response, expected_len: int) -> bytes:
        """Read exactly `expected_len` wire bytes in bounded chunks while tracking exact bytes received."""
        buf = bytearray()
        while True:
            if self.check_cancelled:
                self.check_cancelled()
            remaining = expected_len - len(buf)
            # Read at most one byte past expected_len to detect over-length responses without buffering.
            to_read = min(_STREAM_CHUNK_BYTES, remaining + 1)
            chunk = resp.raw.read(to_read, decode_content=False)
            if not chunk:
                break
            self.bytes_fetched += len(chunk)
            if len(buf) + len(chunk) > expected_len:
                raise InvalidRangeResponseError(
                    f"远端 Range 响应体实际长度超过请求长度（期望 {expected_len} B，已超额读取 {len(buf) + len(chunk)} B）。"
                )
            buf.extend(chunk)
            if self.check_cancelled:
                self.check_cancelled()
        if len(buf) < expected_len:
            raise TruncatedRangeResponseError(
                f"远端 Range 响应提前断流（期望 {expected_len} B，实际仅收到 {len(buf)} B）。"
            )
        return bytes(buf)

    def _probe_size(self) -> int:
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            if self.check_cancelled:
                self.check_cancelled()
            try:
                self.request_count += 1
                with self.session.head(
                    self.url,
                    headers={"Accept-Encoding": "identity"},
                    timeout=(12, self.timeout_sec),
                    allow_redirects=True,
                ) as resp:
                    if resp.status_code == 404:
                        raise FileNotFoundError(f"GBA tile not found (404): {self.url}")
                    if resp.status_code in (400, 401, 403):
                        resp.raise_for_status()
                    if resp.status_code == 200:
                        accept_ranges = str(resp.headers.get("Accept-Ranges") or "").strip().lower()
                        if accept_ranges == "none":
                            raise RangeNotSupportedError(
                                f"远端服务器声明 Accept-Ranges: none，不支持 HTTP Range 分片读取：{self.url}"
                            )
                        clen = str(resp.headers.get("Content-Length") or "").strip()
                        if clen.isdigit() and int(clen) > 0:
                            return int(clen)

                # Fallback to bounded 1-byte Range GET when HEAD returns 405 or omits Content-Length
                if self.check_cancelled:
                    self.check_cancelled()
                self.request_count += 1
                with self.session.get(
                    self.url,
                    headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"},
                    timeout=(12, self.timeout_sec),
                    allow_redirects=True,
                    stream=True,
                ) as rget:
                    if rget.status_code == 404:
                        raise FileNotFoundError(f"GBA tile not found (404): {self.url}")
                    if rget.status_code in (400, 401, 403, 416):
                        rget.raise_for_status()
                    if rget.status_code == 200:
                        raise RangeNotSupportedError(
                            f"探测瓦片大小时服务器忽略 Range 并返回 HTTP 200（拒绝整瓦片下载）：{self.url}"
                        )
                    if rget.status_code in (429, 500, 502, 503, 504):
                        rget.raise_for_status()
                    if rget.status_code != 206:
                        raise RangeNotSupportedError(
                            f"探测瓦片大小时未返回 HTTP 206 Partial Content，实际状态码 {rget.status_code}：{self.url}"
                        )
                    _validate_identity_encoding(rget)
                    parsed_cr = _parse_content_range(rget.headers.get("Content-Range"))
                    if parsed_cr is None:
                        raise InvalidRangeResponseError(
                            f"探测瓦片大小时缺少或无效的 Content-Range 头 ({rget.headers.get('Content-Range')!r})：{self.url}"
                        )
                    cr_start, cr_end, cr_total = parsed_cr
                    if cr_start != 0 or cr_end != 0 or cr_total is None or cr_total <= 0:
                        raise InvalidRangeResponseError(
                            f"探测瓦片大小时 Content-Range 与 bytes=0-0 不匹配 ({rget.headers.get('Content-Range')!r})：{self.url}"
                        )
                    _validate_content_length(rget, 1)
                    # Read exactly the 1 promised byte (checks truncation & accounts wire byte)
                    self._read_bounded_stream(rget, 1)
                    return cr_total
            except (FileNotFoundError, RangeNotSupportedError, InvalidRangeResponseError):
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
        raise RuntimeError(f"探测 GlobalBuildingAtlas 瓦片大小失败（已重试 {self.max_retries} 次）：{last_err}")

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
        n_req = min(len(b), self.max_range_bytes)
        if n_req <= 0:
            return 0
        end = min(self.size - 1, self.pos + n_req - 1)
        expected_len = end - self.pos + 1
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            if self.check_cancelled:
                self.check_cancelled()
            try:
                self.request_count += 1
                with self.session.get(
                    self.url,
                    headers={"Range": f"bytes={self.pos}-{end}", "Accept-Encoding": "identity"},
                    timeout=(12, self.timeout_sec),
                    allow_redirects=True,
                    stream=True,
                ) as resp:
                    if self.check_cancelled:
                        self.check_cancelled()
                    if resp.status_code == 404:
                        raise FileNotFoundError(f"GBA tile not found (404): {self.url}")
                    if resp.status_code in (400, 401, 403, 416):
                        resp.raise_for_status()
                    if resp.status_code == 200:
                        raise RangeNotSupportedError(
                            f"远端服务器忽略了 HTTP Range 请求并返回 200（拒绝整瓦片读入内存）：{self.url}"
                        )
                    if resp.status_code in (429, 500, 502, 503, 504):
                        resp.raise_for_status()
                    if resp.status_code != 206:
                        raise RangeNotSupportedError(
                            f"远端服务器未遵循 HTTP Range (206)，返回状态码 {resp.status_code}：{self.url}"
                        )

                    _validate_identity_encoding(resp)
                    parsed_cr = _parse_content_range(resp.headers.get("Content-Range"))
                    if parsed_cr is None:
                        raise InvalidRangeResponseError(
                            f"远端 206 响应缺少或包含无效 Content-Range ({resp.headers.get('Content-Range')!r})：{self.url}"
                        )
                    cr_start, cr_end, cr_total = parsed_cr
                    if cr_start != self.pos or cr_end != end:
                        raise InvalidRangeResponseError(
                            f"远端 206 响应 Content-Range ({cr_start}-{cr_end}) 与请求区间 ({self.pos}-{end}) 不匹配。"
                        )
                    if cr_total is not None and cr_total != self.size:
                        raise InvalidRangeResponseError(
                            f"远端 206 响应总长度 ({cr_total}) 与探测瓦片长度 ({self.size}) 不一致。"
                        )
                    _validate_content_length(resp, expected_len)

                    data = self._read_bounded_stream(resp, expected_len)
                    got = len(data)
                    b[:got] = data
                    self.pos += got
                    return got
            except (FileNotFoundError, RangeNotSupportedError, InvalidRangeResponseError):
                raise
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
        raise RuntimeError(f"HTTP Range 读取 GlobalBuildingAtlas 失败（已重试 {self.max_retries} 次）：{last_err}")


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


def get_gba_cn_mirror_base_url() -> str:
    """Return configured China domestic OSS/CDN mirror base URL for GBA 2025 tiles, or empty string."""
    for env_key in ("UD_GBA_CN_MIRROR_URL", "UD_OSS_GBA_BASE_URL"):
        raw = os.environ.get(env_key)
        if raw is None:
            continue
        val = raw.strip().rstrip("/")
        if val.lower() in ("0", "off", "none", "false", "disabled"):
            return ""
        if val.startswith(("http://", "https://")):
            return val
    return DEFAULT_CN_GBA_BASE_URL


def get_gba_candidate_base_urls(explicit_base_url: str | None = None) -> list[str]:
    """Resolve ordered candidate base URLs (domestic OSS/proxy mirror first, Source Coop fallback)."""
    if explicit_base_url and explicit_base_url.strip().rstrip("/") != _DEFAULT_GBA_UPSTREAM_URL:
        return [explicit_base_url.strip().rstrip("/")]
    active_upstream = GBA_BASE_URL.strip().rstrip("/")
    if active_upstream != _DEFAULT_GBA_UPSTREAM_URL:
        return [active_upstream]
    cn_base = get_gba_cn_mirror_base_url()
    urls: list[str] = []
    if cn_base:
        urls.append(cn_base)
    if active_upstream and active_upstream not in urls:
        urls.append(active_upstream)
    return urls


def _read_single_gba_tile(
    url: str,
    *,
    tname: str,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    clip_poly: Any,
    fh: float,
    remaining_budget: int,
    start_bldg_id: int,
    base_pct: int,
    total_tiles: int,
    sess: requests.Session,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[list[dict[str, Any]], int, int, bool]:
    """Read matching row groups for one GBA tile URL, returning (features, bytes, reqs, hit)."""
    hf = _HttpRangeFile(url, session=sess, check_cancelled=check_cancelled)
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
        return [], hf.bytes_fetched, hf.request_count, False

    avail_names = set(pf.schema_arrow.names)
    read_cols = [c for c in ("id", "height", "var", "source", "bbox", "geometry") if c in avail_names]
    tile_features: list[dict[str, Any]] = []

    for chunk_idx, rg_i in enumerate(matching_rgs, start=1):
        if check_cancelled:
            check_cancelled()
        if progress_cb:
            sub_pct = base_pct + 10 + int((chunk_idx / max(1, len(matching_rgs))) * (75 / max(1, total_tiles)))
            progress_cb(
                min(92, sub_pct),
                f"正在裁剪拉取 {tname} 命中分块 {chunk_idx}/{len(matching_rgs)}（已提取 {start_bldg_id - 1 + len(tile_features):,} 栋）…",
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
            if len(tile_features) >= remaining_budget:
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
            tile_features.append({
                "type": "Feature",
                "properties": {
                    "bldg_id": start_bldg_id + len(tile_features),
                    "gba_id": str(raw_id or ""),
                    "height_m": h_val,
                    "floor": floor_est,
                    "height_estimated": not h_valid,
                    "floor_estimated": True,
                    "height_method": "gba_2025_lod1" if h_valid else "default_fallback",
                    "height_confidence": conf,
                    "height_source": "gba_2025",
                    "height_var": var_clean,
                    "gba_footprint_source": str(raw_s or ""),
                    "data_source": "gba_2025",
                    "data_year": GBA_DATA_YEAR,
                    "source_citation": GBA_CITATION,
                },
                "geometry": shapely_mapping(geom),
            })
        if len(tile_features) >= remaining_budget:
            break

    return tile_features, hf.bytes_fetched, hf.request_count, True


def query_gba_buildings_for_bbox(
    bbox: tuple[float, float, float, float],
    *,
    floor_height_m: float = 3.2,
    max_buildings: int = 50000,
    max_span_deg: float = 0.25,
    base_url: str | None = None,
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
    candidate_bases = get_gba_candidate_base_urls(base_url)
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
            base_pct = int(((t_idx - 1) / max(1, len(tile_names))) * 85)
            if progress_cb:
                progress_cb(max(5, base_pct + 5), f"正在读取 GlobalBuildingAtlas (2025) 索引 {tname}…")

            last_err: Exception | None = None
            tile_done = False
            for cand_idx, cand_base in enumerate(candidate_bases):
                url = f"{cand_base}/{tname}"
                try:
                    t_feats, b_fetched, r_cnt, hit = _read_single_gba_tile(
                        url,
                        tname=tname,
                        min_lon=min_lon,
                        min_lat=min_lat,
                        max_lon=max_lon,
                        max_lat=max_lat,
                        clip_poly=clip_poly,
                        fh=fh,
                        remaining_budget=max_buildings - len(features),
                        start_bldg_id=len(features) + 1,
                        base_pct=base_pct,
                        total_tiles=len(tile_names),
                        sess=sess,
                        progress_cb=progress_cb,
                        check_cancelled=check_cancelled,
                    )
                    total_bytes_fetched += b_fetched
                    total_reqs += r_cnt
                    if hit:
                        tiles_hit.append(tname)
                        features.extend(t_feats)
                    tile_done = True
                    break
                except FileNotFoundError as exc:
                    last_err = exc
                    if cand_idx + 1 < len(candidate_bases):
                        logger.debug("GBA tile %s missing on %s; trying fallback.", tname, cand_base)
                        continue
                    logger.info("GBA tile %s not present (likely ocean/unmapped); skipping.", tname)
                    tile_done = True
                    break
                except Exception as exc:
                    if exc.__class__.__name__ == "JobCancelledError":
                        raise
                    last_err = exc
                    if cand_idx + 1 < len(candidate_bases):
                        logger.warning("GBA mirror %s failed for %s (%s); falling back.", cand_base, tname, exc)
                        continue
                    raise

            if not tile_done and last_err is not None:
                raise last_err

    observed_features = [f for f in features if not f["properties"]["height_estimated"]]
    observed_heights = [float(f["properties"]["height_m"]) for f in observed_features]
    observed_floors = [int(f["properties"]["floor"]) for f in observed_features]
    valid_h_cnt = len(observed_features)
    est_h_cnt = len(features) - valid_h_cnt
    default_floor_val = max(1, int(round(12.0 / fh)))
    elapsed = time.monotonic() - t0

    summary = {
        "building_count": len(features),
        "valid_height_count": valid_h_cnt,
        "estimated_height_count": est_h_cnt,
        "missing_height_count": est_h_cnt,
        "derived_floor_count": valid_h_cnt,
        "valid_height_ratio": round(valid_h_cnt / max(1, len(features)), 4),
        "mean_height_m": round(sum(observed_heights) / len(observed_heights), 2) if observed_heights else None,
        "max_height_m": round(max(observed_heights), 2) if observed_heights else None,
        "mean_floor": round(sum(observed_floors) / len(observed_floors), 2) if observed_floors else None,
        "max_floor": max(observed_floors) if observed_floors else None,
        "default_fallback_height_m": 12.0,
        "default_fallback_floor": default_floor_val,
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
        if valid_h_cnt > 0:
            h_desc = f"含源高 {valid_h_cnt:,} 栋（源均高 {summary['mean_height_m']} m），默认估计 {est_h_cnt:,} 栋"
        else:
            h_desc = f"无源高，全部 {est_h_cnt:,} 栋按默认估计 12 m / {default_floor_val} 层"
        progress_cb(
            96,
            f"GlobalBuildingAtlas 2025 提取完成：{len(features):,} 栋（{h_desc}，流量 {summary['mb_fetched']} MB）",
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
