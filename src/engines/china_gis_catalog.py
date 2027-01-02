"""National China GIS base-map catalog, resumable downloader, integrity auditor, and admin boundary fetcher.

Zero Streamlit dependency. Safe for packaged read-only Windows installs (writes under UD_USER_DATA_DIR
or user-selected directory) and hot-bundle overlays.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import struct
import time
from typing import Any
import zipfile

import requests

from src.config.paths import get_writable_gis_downloads_dir
from src.utils.geo_transform import transform_geojson_gcj02_to_wgs84

logger = logging.getLogger("ultimateDESIGN.china_gis_catalog")

DATA_REPO = "Chain813/ultimate-design-gis-data"
DEFAULT_RELEASE_TAG = "gis-data-china-202612"
DEFAULT_DATA_YEAR = "2026"
DEFAULT_SNAPSHOT_MONTH = "2026-12"
DEFAULT_CN_MIRROR_BASE_URL = ""
GITHUB_CATALOG_RAW_URL = (
    f"https://raw.githubusercontent.com/{DATA_REPO}/main/catalog.json"
)
GITHUB_RELEASE_BASE_URL = (
    f"https://github.com/{DATA_REPO}/releases/download/{DEFAULT_RELEASE_TAG}"
)
OSM_ATTRIBUTION = "© OpenStreetMap contributors (ODbL 1.0)"
TIANDITU_ADMIN_URL = "https://cloudcenter.tianditu.gov.cn/administrativeDivision"
MNR_STD_MAP_URL = "https://bzdt.ch.mnr.gov.cn/"
DATAV_BOUND_BASE = "https://geo.datav.aliyun.com/areas_v3/bound"
DATAV_ADMIN_YEAR = "2021"
DATAV_ADMIN_BASELINE = "2021-06"
DATAV_APPROVAL_NO = "GS(2020)4619"
DATAV_USAGE_NOTICE = (
    "数据来源阿里云 DataV.GeoAtlas（高德开放平台 2021 基线），仅供高校教学研究与学习交流；"
    "公开发表、出版或正式汇报请前往自然资源部标准地图服务或天地图官网获取最新标准底图并按规定送审。"
)

USER_AGENT = "UltimateDESIGN-GISCatalog/7.2"
WGS84_PRJ_WKT = (
    'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",'
    'SPHEROID["WGS_1984",6378137,298.257223563]],'
    'PRIMEM["Greenwich",0],UNIT["Degree",0.017453292519943295]]'
)


@dataclass(frozen=True)
class ProvinceOsmEntry:
    id: str
    name_zh: str
    pinyin: str
    adcode: str
    approx_mb: float
    geofabrik_path: str

    @property
    def geofabrik_url(self) -> str:
        return f"https://download.geofabrik.de/{self.geofabrik_path}"

    def github_asset_name(self, snapshot_month: str = DEFAULT_SNAPSHOT_MONTH) -> str:
        return f"{self.id}-{snapshot_month}-free.shp.zip"

    def github_mirror_url(
        self,
        release_tag: str = DEFAULT_RELEASE_TAG,
        snapshot_month: str = DEFAULT_SNAPSHOT_MONTH,
    ) -> str:
        return (
            f"https://github.com/{DATA_REPO}/releases/download/"
            f"{release_tag}/{self.github_asset_name(snapshot_month)}"
        )

    def to_dict(
        self,
        release_tag: str = DEFAULT_RELEASE_TAG,
        snapshot_month: str = DEFAULT_SNAPSHOT_MONTH,
    ) -> dict[str, Any]:
        return {
            **asdict(self),
            "geofabrik_url": self.geofabrik_url,
            "github_asset": self.github_asset_name(snapshot_month),
            "github_url": self.github_mirror_url(release_tag, snapshot_month),
            "crs": "EPSG:4326",
            "license": "ODbL-1.0",
            "attribution": OSM_ATTRIBUTION,
            "mirror_snapshot_month": snapshot_month,
            "data_year": snapshot_month[:4],
        }


# Complete 34 provincial-level divisions of China (31 Mainland + Hong Kong + Macau + Taiwan)
CHINA_OSM_PROVINCES: tuple[ProvinceOsmEntry, ...] = (
    ProvinceOsmEntry("beijing", "北京市", "beijing bj", "110000", 70.5, "asia/china/beijing/beijing-latest-free.shp.zip"),
    ProvinceOsmEntry("tianjin", "天津市", "tianjin tj", "120000", 28.5, "asia/china/tianjin/tianjin-latest-free.shp.zip"),
    ProvinceOsmEntry("hebei", "河北省", "hebei hb", "130000", 219.8, "asia/china/hebei/hebei-latest-free.shp.zip"),
    ProvinceOsmEntry("shanxi", "山西省", "shanxi sx", "140000", 69.3, "asia/china/shanxi/shanxi-latest-free.shp.zip"),
    ProvinceOsmEntry("inner-mongolia", "内蒙古自治区", "neimenggu nmg inner mongolia", "150000", 84.9, "asia/china/inner-mongolia/inner-mongolia-latest-free.shp.zip"),
    ProvinceOsmEntry("liaoning", "辽宁省", "liaoning ln", "210000", 54.0, "asia/china/liaoning/liaoning-latest-free.shp.zip"),
    ProvinceOsmEntry("jilin", "吉林省", "jilin jl", "220000", 59.5, "asia/china/jilin/jilin-latest-free.shp.zip"),
    ProvinceOsmEntry("heilongjiang", "黑龙江省", "heilongjiang hlj", "230000", 74.1, "asia/china/heilongjiang/heilongjiang-latest-free.shp.zip"),
    ProvinceOsmEntry("shanghai", "上海市", "shanghai sh", "310000", 45.7, "asia/china/shanghai/shanghai-latest-free.shp.zip"),
    ProvinceOsmEntry("jiangsu", "江苏省", "jiangsu js", "320000", 165.6, "asia/china/jiangsu/jiangsu-latest-free.shp.zip"),
    ProvinceOsmEntry("zhejiang", "浙江省", "zhejiang zj", "330000", 190.0, "asia/china/zhejiang/zhejiang-latest-free.shp.zip"),
    ProvinceOsmEntry("anhui", "安徽省", "anhui ah", "340000", 98.1, "asia/china/anhui/anhui-latest-free.shp.zip"),
    ProvinceOsmEntry("fujian", "福建省", "fujian fj", "350000", 90.3, "asia/china/fujian/fujian-latest-free.shp.zip"),
    ProvinceOsmEntry("jiangxi", "江西省", "jiangxi jx", "360000", 128.5, "asia/china/jiangxi/jiangxi-latest-free.shp.zip"),
    ProvinceOsmEntry("shandong", "山东省", "shandong sd", "370000", 133.0, "asia/china/shandong/shandong-latest-free.shp.zip"),
    ProvinceOsmEntry("henan", "河南省", "henan hn", "410000", 110.6, "asia/china/henan/henan-latest-free.shp.zip"),
    ProvinceOsmEntry("hubei", "湖北省", "hubei hb", "420000", 123.0, "asia/china/hubei/hubei-latest-free.shp.zip"),
    ProvinceOsmEntry("hunan", "湖南省", "hunan hn", "430000", 118.2, "asia/china/hunan/hunan-latest-free.shp.zip"),
    ProvinceOsmEntry("guangdong", "广东省", "guangdong gd", "440000", 322.5, "asia/china/guangdong/guangdong-latest-free.shp.zip"),
    ProvinceOsmEntry("guangxi", "广西壮族自治区", "guangxi gx", "450000", 131.2, "asia/china/guangxi/guangxi-latest-free.shp.zip"),
    ProvinceOsmEntry("hainan", "海南省", "hainan hn", "460000", 19.6, "asia/china/hainan/hainan-latest-free.shp.zip"),
    ProvinceOsmEntry("chongqing", "重庆市", "chongqing cq", "500000", 69.4, "asia/china/chongqing/chongqing-latest-free.shp.zip"),
    ProvinceOsmEntry("sichuan", "四川省", "sichuan sc", "510000", 239.7, "asia/china/sichuan/sichuan-latest-free.shp.zip"),
    ProvinceOsmEntry("guizhou", "贵州省", "guizhou gz", "520000", 62.5, "asia/china/guizhou/guizhou-latest-free.shp.zip"),
    ProvinceOsmEntry("yunnan", "云南省", "yunnan yn", "530000", 210.2, "asia/china/yunnan/yunnan-latest-free.shp.zip"),
    ProvinceOsmEntry("tibet", "西藏自治区", "xizang xz tibet", "540000", 122.1, "asia/china/tibet/tibet-latest-free.shp.zip"),
    ProvinceOsmEntry("shaanxi", "陕西省", "shaanxi sx", "610000", 314.9, "asia/china/shaanxi/shaanxi-latest-free.shp.zip"),
    ProvinceOsmEntry("gansu", "甘肃省", "gansu gs", "620000", 176.1, "asia/china/gansu/gansu-latest-free.shp.zip"),
    ProvinceOsmEntry("qinghai", "青海省", "qinghai qh", "630000", 45.5, "asia/china/qinghai/qinghai-latest-free.shp.zip"),
    ProvinceOsmEntry("ningxia", "宁夏回族自治区", "ningxia nx", "640000", 16.4, "asia/china/ningxia/ningxia-latest-free.shp.zip"),
    ProvinceOsmEntry("xinjiang", "新疆维吾尔自治区", "xinjiang xj", "650000", 113.7, "asia/china/xinjiang/xinjiang-latest-free.shp.zip"),
    ProvinceOsmEntry("taiwan", "中国台湾省", "taiwan tw", "710000", 253.0, "asia/taiwan/taiwan-latest-free.shp.zip"),
    ProvinceOsmEntry("hong-kong", "中国香港特别行政区", "xianggang xg hongkong hk", "810000", 53.0, "asia/china/hong-kong/hong-kong-latest-free.shp.zip"),
    ProvinceOsmEntry("macau", "中国澳门特别行政区", "aomen am macau mo", "820000", 3.7, "asia/china/macau/macau-latest-free.shp.zip"),
)

PROVINCE_BY_ID: dict[str, ProvinceOsmEntry] = {p.id: p for p in CHINA_OSM_PROVINCES}
PROVINCE_BY_ADCODE: dict[str, ProvinceOsmEntry] = {p.adcode: p for p in CHINA_OSM_PROVINCES}

EXPECTED_GEOFABRIK_SHP_LAYERS: tuple[str, ...] = (
    "gis_osm_buildings_a_free_1.shp",
    "gis_osm_landuse_a_free_1.shp",
    "gis_osm_natural_a_free_1.shp",
    "gis_osm_natural_free_1.shp",
    "gis_osm_places_a_free_1.shp",
    "gis_osm_places_free_1.shp",
    "gis_osm_pofw_a_free_1.shp",
    "gis_osm_pofw_free_1.shp",
    "gis_osm_pois_a_free_1.shp",
    "gis_osm_pois_free_1.shp",
    "gis_osm_railways_free_1.shp",
    "gis_osm_roads_free_1.shp",
    "gis_osm_traffic_a_free_1.shp",
    "gis_osm_traffic_free_1.shp",
    "gis_osm_transport_a_free_1.shp",
    "gis_osm_transport_free_1.shp",
    "gis_osm_water_a_free_1.shp",
    "gis_osm_waterways_free_1.shp",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def parse_geofabrik_readme_snapshot(readme_text: str) -> tuple[str, str]:
    """Extract (snapshot_iso, snapshot_date) from a Geofabrik README text."""
    text = (readme_text or "").strip()
    match = re.search(r"\bas of\s+(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z?)?)\b", text, re.I)
    value = match[1] if match else text
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z?)?", value):
        return "", ""
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return "", ""
    return value, value[:10]


def check_disk_space(target_dir: Path, required_bytes: int) -> tuple[bool, int]:
    """Check whether target_dir's filesystem has at least required_bytes free."""
    check_path = target_dir
    while not check_path.exists() and check_path.parent != check_path:
        check_path = check_path.parent
    usage = shutil.disk_usage(check_path)
    return usage.free >= required_bytes, int(usage.free)


def _replace_file_atomic(src: Path, dst: Path, retries: int = 5) -> None:
    """Replace `dst` with `src`, retrying transient Windows AV/file locks and handling cross-volume moves."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            src.replace(dst)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(0.15 * (attempt + 1))
        except OSError as exc:
            # Cross-device link (EXDEV / WinError 17)
            if getattr(exc, "winerror", None) == 17 or getattr(exc, "errno", None) == 18:
                tmp_dst = dst.with_name(f"{dst.name}.swap")
                shutil.copy2(src, tmp_dst)
                tmp_dst.replace(dst)
                src.unlink(missing_ok=True)
                return
            last_err = exc
            time.sleep(0.15 * (attempt + 1))
    raise OSError(f"无法将临时文件写入目标路径 {dst}：{last_err}")


def safe_extract_zip(
    zip_path: Path,
    extract_dir: Path,
    *,
    check_cancelled: Callable[[], None] | None = None,
) -> list[str]:
    """Verify ZIP integrity and extract safely while blocking Zip Slip and Zip Bombs."""
    max_uncompressed = 25 * 1024 * 1024 * 1024  # 25 GB cap
    extract_dir.mkdir(parents=True, exist_ok=True)
    resolved_root = extract_dir.resolve()
    extracted: list[str] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        # 1. Pre-validate declared size AND every member path BEFORE decompressing or writing any file
        total_declared = sum(int(i.file_size) for i in infos)
        if total_declared > max_uncompressed:
            raise ValueError(f"ZIP 解压体积异常过大 ({total_declared / (1024**3):.1f} GB)，已中止。")

        validated_entries: list[tuple[zipfile.ZipInfo, Path]] = []
        for info in infos:
            member = info.filename
            if not member or member.endswith(("/", "\\")):
                continue
            norm_member = member.replace("\\", "/")
            if norm_member.startswith("/") or any(":" in seg for seg in norm_member.split("/")):
                raise ValueError(f"检测到非法 ZIP 路径（禁止绝对路径或流语法）：{member}")
            dest = (resolved_root / norm_member).resolve()
            if resolved_root not in dest.parents or dest == resolved_root:
                raise ValueError(f"检测到 ZIP 路径穿越风险：{member}")
            validated_entries.append((info, dest))

        # 2. Stream-extract with runtime extracted-byte cap (blocks spoofed headers) and CRC checks via zf.open()
        bytes_written = 0
        for info, dest in validated_entries:
            if check_cancelled:
                check_cancelled()
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, dest.open("wb") as dst:
                while True:
                    if check_cancelled:
                        check_cancelled()
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    bytes_written += len(chunk)
                    if bytes_written > max_uncompressed:
                        raise ValueError("ZIP 实际解压字节数超过安全上限（疑似解压炸弹），已中止。")
                    dst.write(chunk)
            extracted.append(info.filename)

    return extracted


def inspect_shapefile_dir(folder: Path) -> dict[str, Any]:
    """Audit Shapefiles in `folder` for common real-world corruptions.

    Checks:
      1. Empty directory (0 `.shp` files -> error)
      2. `.shx` missing, truncated (<100 bytes), or header length mismatch
      3. `.shp` header length vs actual file size corruption & non-finite bbox
      4. `.dbf` missing, truncated (<32 bytes), or record count mismatch vs `.shx`
      5. `.prj` CRS vs coordinate magnitude mismatch (lon/lat degrees falsely tagged as meters)
      6. Missing `.cpg` encoding sidecar
      7. Abnormally truncated OSM layers (e.g., water_a with <= 1 feature)
    """
    issues: list[dict[str, Any]] = []
    layers_summary: list[dict[str, Any]] = []

    if not folder.exists():
        return {"status": "error", "layer_count": 0, "issues": [{"severity": "error", "layer": "", "message": "目录不存在"}], "layers": []}

    shp_files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".shp"),
        key=lambda p: p.name.lower(),
    )
    if not shp_files:
        return {
            "status": "error",
            "layer_count": 0,
            "issues": [{"severity": "error", "layer": "", "message": "目录中未找到任何 .shp 图层文件。"}],
            "layers": [],
        }

    for shp_path in shp_files:
        # Use direct with_suffix on shp_path (never strip first) so filenames with dots like `admin.2021.shp` work!
        shx_path = shp_path.with_suffix(".shx")
        dbf_path = shp_path.with_suffix(".dbf")
        prj_path = shp_path.with_suffix(".prj")
        cpg_path = shp_path.with_suffix(".cpg")
        lname = shp_path.name

        try:
            with shp_path.open("rb") as f:
                hdr = f.read(100)
            if len(hdr) < 100:
                issues.append({"severity": "error", "layer": lname, "message": ".shp 文件头不完整（小于 100 字节）"})
                continue
            shp_len_bytes = struct.unpack(">i", hdr[24:28])[0] * 2
            actual_shp_bytes = shp_path.stat().st_size
            xmin, ymin, xmax, ymax = struct.unpack("<4d", hdr[36:68])
            bbox_finite = all(math.isfinite(v) for v in (xmin, ymin, xmax, ymax))
            if not bbox_finite:
                issues.append({"severity": "error", "layer": lname, "message": ".shp 包围盒坐标包含 NaN/Inf 异常值。"})

            if shp_len_bytes != actual_shp_bytes:
                issues.append({
                    "severity": "error",
                    "layer": lname,
                    "message": f".shp 文件头长度({shp_len_bytes})与实际大小({actual_shp_bytes})不一致，文件可能截断。",
                })

            shx_records = None
            if not shx_path.exists():
                issues.append({"severity": "error", "layer": lname, "message": "缺少必需的 .shx 索引文件"})
            else:
                with shx_path.open("rb") as f:
                    shdr = f.read(100)
                if len(shdr) < 100:
                    issues.append({"severity": "error", "layer": lname, "message": ".shx 索引文件损坏或截断（小于 100 字节）。"})
                else:
                    shx_hdr_bytes = struct.unpack(">i", shdr[24:28])[0] * 2
                    actual_shx_bytes = shx_path.stat().st_size
                    shx_records = max(0, (actual_shx_bytes - 100) // 8)
                    if shx_hdr_bytes != actual_shx_bytes:
                        issues.append({
                            "severity": "error",
                            "layer": lname,
                            "message": f".shx 索引头长度({shx_hdr_bytes})与实际大小({actual_shx_bytes})不匹配，GDAL/QGIS 将无法读取。",
                        })

            dbf_records = None
            if not dbf_path.exists():
                issues.append({"severity": "error", "layer": lname, "message": "缺少必需的 .dbf 属性表文件"})
            else:
                with dbf_path.open("rb") as f:
                    dhdr = f.read(32)
                if len(dhdr) < 32:
                    issues.append({"severity": "error", "layer": lname, "message": ".dbf 属性表文件损坏或截断（小于 32 字节）。"})
                else:
                    dbf_records = struct.unpack("<I", dhdr[4:8])[0]
                    if shx_records is not None and dbf_records != shx_records:
                        issues.append({
                            "severity": "error",
                            "layer": lname,
                            "message": f".shx 记录数({shx_records})与 .dbf 记录数({dbf_records})不一致。",
                        })

            prj_text = ""
            if not prj_path.exists():
                issues.append({"severity": "warn", "layer": lname, "message": "缺少 .prj 坐标系定义文件"})
            else:
                prj_text = prj_path.read_text(encoding="utf-8-sig", errors="replace").strip()
                is_proj = prj_text.startswith(("PROJCS[", "PROJCRS["))
                looks_geographic = bbox_finite and (
                    -180.5 <= xmin <= 180.5 and -180.5 <= xmax <= 180.5 and -90.5 <= ymin <= 90.5 and -90.5 <= ymax <= 90.5
                )
                if is_proj and looks_geographic and (dbf_records or 0) > 0:
                    issues.append({
                        "severity": "error",
                        "layer": lname,
                        "message": "坐标数值属于经纬度（度），但 .prj 被错误定义为平面投影（米），疑似误用了 DefineProjection。",
                    })

            if not cpg_path.exists():
                issues.append({"severity": "warn", "layer": lname, "message": "缺少 .cpg 字符编码声明，中文属性可能乱码"})

            if lname.lower() == "gis_osm_water_a_free_1.shp" and dbf_records is not None and dbf_records <= 1:
                issues.append({
                    "severity": "warn",
                    "layer": lname,
                    "message": f"面状水系仅含 {dbf_records} 条要素，疑似被意外覆盖或裁空。",
                })

            crs_kind = (
                "PROJCS"
                if prj_text.startswith(("PROJCS[", "PROJCRS["))
                else ("GEOGCS" if prj_text.startswith(("GEOGCS[", "GEOGCRS[")) else "UNKNOWN")
            )
            layers_summary.append({
                "name": lname,
                "records": dbf_records if dbf_records is not None else shx_records,
                "size_bytes": actual_shp_bytes,
                "bbox": [round(xmin, 5), round(ymin, 5), round(xmax, 5), round(ymax, 5)] if bbox_finite else None,
                "crs_kind": crs_kind,
            })
        except Exception as exc:
            issues.append({"severity": "error", "layer": lname, "message": f"文件头解析异常：{exc}"})

    has_error = any(i["severity"] == "error" for i in issues)
    has_warn = any(i["severity"] == "warn" for i in issues)
    return {
        "status": "error" if has_error else ("warn" if has_warn else "ok"),
        "layer_count": len(shp_files),
        "issues": issues,
        "layers": layers_summary,
    }


def download_file_resumable(
    url: str,
    dest_path: Path,
    staging_dir: Path,
    *,
    expected_sha256: str | None = None,
    max_retries: int = 3,
    timeout_sec: int = 45,
    progress_cb: Callable[[int, int | None, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Download `url` atomically via `.part` staging with ETag/Last-Modified-guarded HTTP Range resume."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = staging_dir / f"{dest_path.name}.part"
    meta_path = staging_dir / f"{dest_path.name}.part.json"

    last_err: Exception | None = None
    with requests.Session() as session:
        session.headers.update({"User-Agent": USER_AGENT})

        for attempt in range(1, max(1, int(max_retries)) + 1):
            if check_cancelled:
                check_cancelled()
            try:
                existing_size = part_path.stat().st_size if part_path.exists() else 0
                saved_meta: dict[str, Any] = {}
                if meta_path.exists():
                    try:
                        saved_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    except Exception:
                        saved_meta = {}

                # Only resume if URL matches and we have a strong validator (strong ETag or Last-Modified)
                saved_etag = str(saved_meta.get("etag") or "").strip()
                saved_lm = str(saved_meta.get("last_modified") or "").strip()
                strong_etag = saved_etag if (saved_etag and not saved_etag.startswith("W/")) else ""
                headers: dict[str, str] = {}
                if existing_size > 0 and saved_meta.get("url") == url and (strong_etag or saved_lm):
                    headers["Range"] = f"bytes={existing_size}-"
                    headers["If-Range"] = strong_etag or saved_lm
                else:
                    existing_size = 0

                effective_last_modified = saved_lm
                with session.get(url, headers=headers, stream=True, timeout=(15, timeout_sec)) as resp:
                    if resp.status_code == 416 and existing_size > 0:
                        # Only accept 416 as complete when Content-Range explicitly confirms total == existing_size
                        cr = str(resp.headers.get("Content-Range") or "")
                        m_cr = re.search(r"bytes\s+\*/(\d+)", cr)
                        if m_cr and int(m_cr.group(1)) == existing_size:
                            resp.close()
                        else:
                            resp.close()
                            part_path.unlink(missing_ok=True)
                            meta_path.unlink(missing_ok=True)
                            raise IOError(f"续传偏移与远端文件大小不匹配（HTTP 416, Content-Range={cr!r}），将重新下载。")
                    else:
                        resp.raise_for_status()
                        resumed = resp.status_code == 206 and existing_size > 0
                        if resumed:
                            cr = str(resp.headers.get("Content-Range") or "")
                            m_206 = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", cr)
                            resp_etag = str(resp.headers.get("ETag") or "").strip()
                            if not m_206 or int(m_206.group(1)) != existing_size:
                                part_path.unlink(missing_ok=True)
                                meta_path.unlink(missing_ok=True)
                                raise IOError(f"断点续传 Content-Range 起始偏移不匹配（{cr!r}），将重新下载。")
                            if strong_etag and resp_etag and not resp_etag.startswith("W/") and resp_etag != strong_etag:
                                part_path.unlink(missing_ok=True)
                                meta_path.unlink(missing_ok=True)
                                raise IOError("远端文件 ETag 已变更，重新从头下载。")
                        else:
                            existing_size = 0

                        content_len_hdr = resp.headers.get("Content-Length")
                        rem_bytes = int(content_len_hdr) if content_len_hdr and content_len_hdr.isdigit() else None
                        total_bytes = (existing_size + rem_bytes) if rem_bytes is not None else None

                        # Disk space preflight (3.5x archive size minus already staged bytes)
                        if total_bytes and total_bytes > 0:
                            needed = max(int(total_bytes * 3.5) - existing_size, (rem_bytes or total_bytes) + 50 * 1024 * 1024)
                            ok_space, free_bytes = check_disk_space(dest_path.parent, needed)
                            if not ok_space:
                                raise OSError(
                                    f"目标磁盘剩余空间不足：剩余 {free_bytes / (1024**3):.2f} GB，"
                                    f"需要至少 {needed / (1024**3):.2f} GB（含解压空间）。"
                                )

                        resp_etag = str(resp.headers.get("ETag") or "").strip()
                        resp_lm = str(resp.headers.get("Last-Modified") or "").strip()
                        effective_last_modified = resp_lm or (saved_lm if resumed else "")
                        meta_payload = {
                            "url": url,
                            "etag": resp_etag or (saved_etag if resumed else ""),
                            "last_modified": effective_last_modified,
                            "total_bytes": total_bytes,
                        }
                        meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8")

                        mode = "ab" if resumed else "wb"
                        downloaded = existing_size
                        last_report = time.monotonic()
                        with part_path.open(mode) as fh:
                            for chunk in resp.iter_content(chunk_size=256 * 1024):
                                if check_cancelled:
                                    check_cancelled()
                                if not chunk:
                                    continue
                                fh.write(chunk)
                                downloaded += len(chunk)
                                now = time.monotonic()
                                if progress_cb and (now - last_report >= 0.25 or (total_bytes and downloaded >= total_bytes)):
                                    last_report = now
                                    progress_cb(downloaded, total_bytes, url)

                        if total_bytes is not None and downloaded < total_bytes:
                            raise IOError(f"下载提前中断：{downloaded}/{total_bytes} bytes")

                sha256_hex = compute_sha256(part_path)
                if expected_sha256 and sha256_hex.lower() != expected_sha256.strip().lower():
                    part_path.unlink(missing_ok=True)
                    meta_path.unlink(missing_ok=True)
                    raise ValueError(f"SHA-256 校验失败：期望 {expected_sha256[:12]}…，实际 {sha256_hex[:12]}…")

                _replace_file_atomic(part_path, dest_path)
                meta_path.unlink(missing_ok=True)
                final_size = dest_path.stat().st_size
                if progress_cb:
                    progress_cb(final_size, final_size, url)
                return {
                    "path": str(dest_path),
                    "size_bytes": final_size,
                    "sha256": sha256_hex,
                    "url": url,
                    "last_modified": effective_last_modified,
                }
            except Exception as exc:
                # Never retry explicit cancellation or disk-full errors
                if exc.__class__.__name__ == "JobCancelledError" or (isinstance(exc, OSError) and "剩余空间不足" in str(exc)):
                    raise
                last_err = exc
                logger.warning("Download attempt %d/%d failed for %s: %s", attempt, max_retries, url, exc)
                if attempt < max_retries:
                    delay = min(6.0, 1.5 * attempt)
                    deadline = time.monotonic() + delay
                    while time.monotonic() < deadline:
                        if check_cancelled:
                            check_cancelled()
                        time.sleep(0.2)

    raise RuntimeError(f"下载失败（已重试 {max_retries} 次）：{last_err}")


def get_cn_mirror_base_url() -> str:
    """Return configured China domestic OSS/CDN mirror base URL (no trailing slash), or empty string."""
    for env_key in ("UD_GIS_CN_MIRROR_URL", "UD_OSS_GIS_BASE_URL"):
        raw = os.environ.get(env_key)
        if raw is None:
            continue
        val = raw.strip().rstrip("/")
        if val.lower() in ("0", "off", "none", "false", "disabled"):
            return ""
        if val.startswith(("http://", "https://")):
            return val
    return DEFAULT_CN_MIRROR_BASE_URL


def fetch_remote_mirror_catalog(timeout_sec: int = 6) -> dict[str, Any] | None:
    """Optionally fetch latest `catalog.json` (preferring configured domestic OSS/CDN mirror)."""
    cn_base = get_cn_mirror_base_url()
    urls = [f"{cn_base}/catalog.json", GITHUB_CATALOG_RAW_URL] if cn_base else [GITHUB_CATALOG_RAW_URL]
    for url in urls:
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=timeout_sec,
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get("provinces"), list):
                    return data
        except Exception as exc:
            logger.debug("Remote mirror catalog unavailable at %s (%s).", url, exc)
    return None


def get_gis_catalog_summary(
    download_root: Path | None = None,
    try_remote_manifest: bool = False,
) -> dict[str, Any]:
    """Return full 34-province OSM catalog + 2021 DataV admin presets + disk info."""
    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    root.mkdir(parents=True, exist_ok=True)
    _, free_bytes = check_disk_space(root, 0)

    remote_manifest = fetch_remote_mirror_catalog() if try_remote_manifest else None
    release_tag = DEFAULT_RELEASE_TAG
    snapshot_month = DEFAULT_SNAPSHOT_MONTH
    mirror_sha_map: dict[str, dict[str, Any]] = {}
    if remote_manifest:
        release_tag = str(remote_manifest.get("release_tag") or DEFAULT_RELEASE_TAG)
        snapshot_month = str(remote_manifest.get("snapshot_month") or DEFAULT_SNAPSHOT_MONTH)
        for item in remote_manifest.get("provinces", []):
            if isinstance(item, dict) and item.get("id"):
                mirror_sha_map[str(item["id"])] = item

    provinces: list[dict[str, Any]] = []
    for entry in CHINA_OSM_PROVINCES:
        d = entry.to_dict(release_tag=release_tag, snapshot_month=snapshot_month)
        m = mirror_sha_map.get(entry.id)
        if m:
            if m.get("github_url"):
                d["github_url"] = str(m["github_url"])
            if m.get("sha256"):
                d["mirror_sha256"] = str(m["sha256"])
            if m.get("snapshot_date"):
                d["mirror_snapshot_date"] = str(m["snapshot_date"])
            if m.get("size_bytes"):
                d["approx_mb"] = round(float(m["size_bytes"]) / (1024 * 1024), 1)
        provinces.append(d)

    return {
        "status": "ok",
        "download_root": str(root),
        "free_space_gb": round(free_bytes / (1024**3), 2),
        "osm": {
            "data_year": snapshot_month[:4],
            "mirror_snapshot_month": snapshot_month,
            "mirror_release_tag": release_tag,
            "data_repo": DATA_REPO,
            "license": "ODbL-1.0",
            "attribution": OSM_ATTRIBUTION,
            "crs": "EPSG:4326",
            "province_count": len(provinces),
            "provinces": provinces,
        },
        "admin_boundary": {
            "data_year": DATAV_ADMIN_YEAR,
            "baseline": DATAV_ADMIN_BASELINE,
            "approval_no": DATAV_APPROVAL_NO,
            "source_name": "阿里云 DataV.GeoAtlas（高德 2021 基线，仅软件内直连拉取）",
            "usage_notice": DATAV_USAGE_NOTICE,
            "official_links": [
                {"label": "天地图官方行政区划（2024+ CGCS2000 审图号底图）", "url": TIANDITU_ADMIN_URL},
                {"label": "自然资源部标准地图服务系统", "url": MNR_STD_MAP_URL},
            ],
            "presets": [
                {"adcode": "100000", "name": "中华人民共和国（全国 34 省 + 南海十段线）", "level": "country"},
                *[{"adcode": p.adcode, "name": p.name_zh, "level": "province"} for p in CHINA_OSM_PROVINCES],
            ],
        },
    }


def download_province_osm(
    province_id: str,
    *,
    source: str = "auto",
    custom_url: str | None = None,
    download_root: Path | None = None,
    remote_manifest: dict[str, Any] | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Download, verify, and extract a provincial OSM Shapefile pack with explicit year metadata.

    Immutable layout:
      <root>/staging/*.part
      <root>/raw/osm/<YYYY-MM>/<province>-<YYYY-MM>-free.shp.zip
      <root>/normalized/osm/<YYYY-MM>/<province>/  (extracted shapefiles + dataset_metadata.json)
    """
    pid = (province_id or "").strip().lower()
    entry = PROVINCE_BY_ID.get(pid) or PROVINCE_BY_ADCODE.get(pid)
    if entry is None:
        raise ValueError(f"不支持的省级代码：{province_id}")

    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    staging_dir = root / "staging"
    staging_dir.mkdir(parents=True, exist_ok=True)

    cn_base = get_cn_mirror_base_url()
    # Fetch remote catalog only when mirror source may be used and not pre-fetched by batch caller
    remote_meta = (
        remote_manifest
        if remote_manifest is not None
        else (fetch_remote_mirror_catalog() if source in ("auto", "github", "cn_mirror") else None)
    )
    release_tag = str((remote_meta or {}).get("release_tag") or DEFAULT_RELEASE_TAG)
    mirror_month = str((remote_meta or {}).get("snapshot_month") or DEFAULT_SNAPSHOT_MONTH)
    mirror_sha: str | None = None
    mirror_url = entry.github_mirror_url(release_tag, mirror_month)
    cn_mirror_url = f"{cn_base}/{entry.github_asset_name(mirror_month)}" if cn_base else ""
    if remote_meta:
        for item in remote_meta.get("provinces", []):
            if isinstance(item, dict) and item.get("id") == entry.id:
                if item.get("cn_url"):
                    cn_mirror_url = str(item["cn_url"])
                if item.get("github_url"):
                    mirror_url = str(item["github_url"])
                if item.get("sha256"):
                    mirror_sha = str(item["sha256"])
                break

    candidates: list[tuple[str, str, str | None]] = []
    if source == "custom":
        if not (custom_url and custom_url.strip().startswith(("http://", "https://"))):
            raise ValueError("自定义下载源必须提供有效的 http(s) URL。")
        candidates.append(("custom", custom_url.strip(), None))
    elif source == "cn_mirror":
        if not cn_mirror_url:
            raise ValueError("未配置国内 OSS/CDN 镜像地址（UD_GIS_CN_MIRROR_URL）。")
        candidates.append(("cn_mirror", cn_mirror_url, mirror_sha))
    elif source == "geofabrik":
        candidates.append(("geofabrik", entry.geofabrik_url, None))
    elif source == "github":
        candidates.append(("github", mirror_url, mirror_sha))
    else:
        # auto: China domestic OSS/CDN mirror first (if configured), then Geofabrik, then GitHub
        if cn_mirror_url:
            candidates.append(("cn_mirror", cn_mirror_url, mirror_sha))
        candidates.append(("geofabrik", entry.geofabrik_url, None))
        candidates.append(("github", mirror_url, mirror_sha))

    used_source = ""
    dl_info: dict[str, Any] | None = None
    readme_text = ""
    tmp_zip = staging_dir / f"{entry.id}-download.zip"
    errors: list[str] = []

    for src_name, url, exp_sha in candidates:
        if check_cancelled:
            check_cancelled()
        try:
            if progress_cb:
                label = (
                    "国内高速镜像 (OSS)"
                    if src_name == "cn_mirror"
                    else (
                        "Geofabrik 官方实时源"
                        if src_name == "geofabrik"
                        else ("GitHub 归档镜像" if src_name == "github" else "自定义源")
                    )
                )
                progress_cb(5, f"正在连接 {label} 下载 {entry.name_zh} OSM…")

            def _dl_cb(done_b: int, total_b: int | None, _u: str) -> None:
                if progress_cb:
                    pct = int(5 + min(75, (done_b / total_b) * 75)) if total_b and total_b > 0 else 40
                    mb_done = done_b / (1024 * 1024)
                    mb_tot = f" / {total_b / (1024 * 1024):.1f} MB" if total_b else ""
                    progress_cb(pct, f"正在下载 {entry.name_zh} ({src_name})：{mb_done:.1f} MB{mb_tot}")

            cand_dl = download_file_resumable(
                url,
                tmp_zip,
                staging_dir,
                expected_sha256=exp_sha,
                max_retries=3,
                progress_cb=_dl_cb,
                check_cancelled=check_cancelled,
            )
            if check_cancelled:
                check_cancelled()
            # Verify valid ZIP & read README inside candidates loop so HTML-200 / corrupt zips fall back automatically
            if progress_cb:
                progress_cb(82, f"正在校验 {entry.name_zh} 压缩包完整性与快照年份…")
            cand_readme = ""
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                if not any(n.lower().endswith(".shp") for n in zf.namelist()):
                    raise ValueError("压缩包中未包含任何 .shp 图层文件")
                for name in zf.namelist():
                    if name.upper().endswith("README") or name.upper().endswith("README.TXT"):
                        cand_readme = zf.read(name).decode("utf-8", errors="replace")
                        break
            dl_info = cand_dl
            readme_text = cand_readme
            used_source = src_name
            break
        except Exception as exc:
            if exc.__class__.__name__ == "JobCancelledError" or (isinstance(exc, OSError) and "剩余空间不足" in str(exc)):
                raise
            tmp_zip.unlink(missing_ok=True)
            errors.append(f"{src_name}: {exc}")
            logger.warning("OSM download source %s failed for %s: %s", src_name, entry.id, exc)

    if dl_info is None:
        raise RuntimeError(f"{entry.name_zh} OSM 下载失败：{'；'.join(errors)}")

    snapshot_iso, snapshot_date = parse_geofabrik_readme_snapshot(readme_text)
    snapshot_month = snapshot_date[:7] or "unknown"
    data_year = snapshot_date[:4]

    # Atomically extract into a sibling staging dir first, then swap into extract_dir & raw_zip_dir
    extract_dir = root / "normalized" / "osm" / snapshot_month / entry.id
    tmp_extract_dir = staging_dir / f"{entry.id}-extract-{int(time.time() * 1000)}"
    if tmp_extract_dir.exists():
        shutil.rmtree(tmp_extract_dir, ignore_errors=True)
    try:
        if progress_cb:
            progress_cb(88, f"正在安全解压 {entry.name_zh} ({snapshot_date or '日期未知'})…")
        extracted_files = safe_extract_zip(tmp_zip, tmp_extract_dir, check_cancelled=check_cancelled)
        if check_cancelled:
            check_cancelled()
        if progress_cb:
            progress_cb(95, f"正在对 {entry.name_zh} 执行 Shapefile 完整性体检…")
        audit = inspect_shapefile_dir(tmp_extract_dir)

        raw_zip_dir = root / "raw" / "osm" / snapshot_month
        raw_zip_dir.mkdir(parents=True, exist_ok=True)
        final_zip = raw_zip_dir / f"{entry.id}-{snapshot_month}-free.shp.zip"
        _replace_file_atomic(tmp_zip, final_zip)

        extract_dir.parent.mkdir(parents=True, exist_ok=True)
        if extract_dir.exists():
            shutil.rmtree(extract_dir, ignore_errors=True)
        shutil.move(str(tmp_extract_dir), str(extract_dir))
    except Exception:
        shutil.rmtree(tmp_extract_dir, ignore_errors=True)
        raise

    metadata = {
        "dataset_id": f"osm-cn-{entry.adcode}-{snapshot_month}",
        "kind": "osm_province",
        "province_id": entry.id,
        "region": entry.name_zh,
        "adcode": entry.adcode,
        "data_year": data_year,
        "snapshot_month": snapshot_month,
        "snapshot_date": snapshot_date,
        "snapshot_iso": snapshot_iso,
        "snapshot_source": "geofabrik_readme" if snapshot_date else "unknown",
        "downloaded_at": _utc_now_iso(),
        "source": used_source,
        "source_url": dl_info["url"],
        "crs": "EPSG:4326",
        "license": "ODbL-1.0",
        "attribution": OSM_ATTRIBUTION,
        "zip_path": str(final_zip),
        "extract_dir": str(extract_dir),
        "size_bytes": dl_info["size_bytes"],
        "sha256": dl_info["sha256"],
        "extracted_file_count": len(extracted_files),
        "audit": {
            "status": audit["status"],
            "layer_count": audit["layer_count"],
            "issue_count": len(audit["issues"]),
        },
    }
    (extract_dir / "dataset_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if progress_cb:
        progress_cb(100, f"{entry.name_zh} OSM ({snapshot_date or '日期未知'}) 下载并校验完成")
    return {
        "status": "ok",
        "metadata": metadata,
        "audit": audit,
        "output_path": str(extract_dir),
    }


def resolve_province_selection(
    province_ids: list[str] | tuple[str, ...] | None = None,
    *,
    scope: str | None = None,
) -> list[ProvinceOsmEntry]:
    """Resolve single, multi-province, or full-country ('all') selection into canonical ordered entries."""
    clean_scope = (scope or "").strip().lower()
    raw_ids = [str(p).strip().lower() for p in (province_ids or []) if str(p).strip()]
    if clean_scope in ("all", "national", "china") or any(p in ("all", "national", "china", "*") for p in raw_ids):
        return list(CHINA_OSM_PROVINCES)

    seen: set[str] = set()
    invalid: list[str] = []
    chosen: list[ProvinceOsmEntry] = []
    for pid in raw_ids:
        entry = PROVINCE_BY_ID.get(pid) or PROVINCE_BY_ADCODE.get(pid)
        if entry is None:
            invalid.append(pid)
            continue
        if entry.id not in seen:
            seen.add(entry.id)
            chosen.append(entry)
    if invalid:
        raise ValueError(f"包含不支持的省级代码：{', '.join(invalid[:8])}")
    if not chosen:
        raise ValueError("请至少选择一个省份，或选择全国（scope='all'）。")
    return chosen


def download_provinces_osm_batch(
    province_ids: list[str] | tuple[str, ...] | None = None,
    *,
    scope: str | None = None,
    source: str = "auto",
    custom_url: str | None = None,
    skip_existing: bool = True,
    download_root: Path | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Sequentially download, verify, and extract multiple or all 34 Chinese provinces with resume support.

    Designed for safe multi-province or full-national downloads:
      - Upfront disk-space preflight for the entire pending selection (3.5x compressed headroom).
      - Skips already-verified local provinces when `skip_existing=True` so interrupted national runs resume cleanly.
      - Fetches remote mirror `catalog.json` once per batch instead of per province.
      - Respects cancellation and disk-full aborts immediately.
    """
    entries = resolve_province_selection(province_ids, scope=scope)
    if source == "custom" and len(entries) > 1:
        raise ValueError("自定义镜像 URL 仅支持单省下载；多省或全国批量下载请选择自动、Geofabrik 或 GitHub 归档镜像。")
    if source == "custom" and not (custom_url and custom_url.strip().startswith(("http://", "https://"))):
        raise ValueError("自定义下载源必须提供有效的 http(s) URL。")

    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    root.mkdir(parents=True, exist_ok=True)

    # Identify already-downloaded healthy provinces so interrupted batch/national runs skip them cleanly
    existing_by_pid: dict[str, dict[str, Any]] = {}
    if skip_existing:
        for item in list_local_downloads(download_root=root):
            if item.get("kind") != "osm_province":
                continue
            pid = str(item.get("province_id") or "").lower()
            raw_extract = str(item.get("extract_dir") or "").strip()
            if not pid or not raw_extract:
                continue
            extract_dir = Path(raw_extract)
            audit_info = item.get("audit") or {}
            audit_status = str(audit_info.get("status", ""))
            layer_cnt = int(audit_info.get("layer_count") or 0)
            if (
                extract_dir.is_dir()
                and audit_status != "error"
                and layer_cnt > 0
                and pid not in existing_by_pid
            ):
                existing_by_pid[pid] = item

    pending_entries = [e for e in entries if not (skip_existing and e.id in existing_by_pid)]

    # Upfront total disk space preflight (3.5x compressed size, aligned with download_file_resumable)
    est_pending_bytes = int(sum(e.approx_mb for e in pending_entries) * 1024 * 1024)
    if est_pending_bytes > 0:
        needed_bytes = max(int(est_pending_bytes * 3.5), est_pending_bytes + 100 * 1024 * 1024)
        ok_space, free_bytes = check_disk_space(root, needed_bytes)
        if not ok_space:
            raise OSError(
                f"目标磁盘剩余空间不足以完成本次 {len(pending_entries)} 省批量下载："
                f"当前剩余 {free_bytes / (1024**3):.2f} GB，预计含解压需预留约 {needed_bytes / (1024**3):.2f} GB。"
                "请点击“改目录”切换至大容量磁盘（如 D:/E:），或减少勾选省份数量。"
            )

    # Fetch remote mirror manifest once for the whole batch
    remote_manifest = fetch_remote_mirror_catalog() if (pending_entries and source in ("auto", "github")) else None

    total = len(entries)
    succeeded: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []

    for idx, entry in enumerate(entries, start=1):
        if check_cancelled:
            check_cancelled()

        base_pct = ((idx - 1) / total) * 100.0
        span_pct = 100.0 / total

        if skip_existing and entry.id in existing_by_pid:
            prev = existing_by_pid[entry.id]
            skipped.append({
                "province_id": entry.id,
                "region": entry.name_zh,
                "snapshot_date": prev.get("snapshot_date") or prev.get("data_year") or "",
                "output_path": str(prev.get("extract_dir") or ""),
            })
            if progress_cb:
                progress_cb(
                    min(99, int(idx / total * 100)),
                    f"[{idx}/{total}] 已跳过本机已有省包：{entry.name_zh} ({prev.get('snapshot_date', '')})",
                )
            continue

        def _sub_cb(sub_pct: int, sub_msg: str, _i: int = idx, _b: float = base_pct, _s: float = span_pct) -> None:
            if progress_cb:
                overall = min(99, int(_b + (max(0, min(100, sub_pct)) / 100.0) * _s))
                progress_cb(overall, f"[{_i}/{total}] {sub_msg}")

        try:
            res = download_province_osm(
                entry.id,
                source=source,
                custom_url=custom_url if source == "custom" else None,
                download_root=root,
                remote_manifest=remote_manifest,
                progress_cb=_sub_cb,
                check_cancelled=check_cancelled,
            )
            succeeded.append({
                "province_id": entry.id,
                "region": entry.name_zh,
                "snapshot_date": res["metadata"]["snapshot_date"],
                "output_path": res["output_path"],
                "size_bytes": res["metadata"]["size_bytes"],
            })
        except Exception as exc:
            if exc.__class__.__name__ == "JobCancelledError" or (isinstance(exc, OSError) and "剩余空间不足" in str(exc)):
                raise
            logger.warning("Batch OSM download failed for %s (%s): %s", entry.id, entry.name_zh, exc)
            failed.append({"province_id": entry.id, "region": entry.name_zh, "error": str(exc)})

    summary_msg = (
        f"批量下载结束：新下载 {len(succeeded)} 省，跳过已有 {len(skipped)} 省"
        + (f"，失败 {len(failed)} 省（可重新点击断点续传）" if failed else "，全部成功")
    )
    if progress_cb:
        progress_cb(100, summary_msg)

    status = "ok" if not failed else ("partial" if (succeeded or skipped) else "error")
    if status == "error":
        raise RuntimeError(f"本次选中的 {total} 个省份全部下载失败：{failed[0]['region']} - {failed[0]['error']}")

    return {
        "status": status,
        "message": summary_msg,
        "total": total,
        "succeeded_count": len(succeeded),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "succeeded": succeeded,
        "skipped": skipped,
        "failed": failed,
        "output_path": str(root / "normalized" / "osm"),
        "download_root": str(root),
    }


def import_local_osm_zip(
    zip_path: str | Path,
    province_id: str | None = None,
    *,
    download_root: Path | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Validate, extract, and register a locally provided Geofabrik `.shp.zip` (offline campus fallback)."""
    src = Path(zip_path)
    if not src.is_file():
        raise FileNotFoundError(f"本地压缩包不存在：{src}")

    # Infer province_id from filename if not explicitly given
    pid = (province_id or "").strip().lower()
    if not pid:
        fname_low = src.name.lower()
        for entry in CHINA_OSM_PROVINCES:
            if fname_low.startswith(entry.id):
                pid = entry.id
                break
    entry = PROVINCE_BY_ID.get(pid)
    region_name = entry.name_zh if entry else src.stem
    adcode = entry.adcode if entry else "000000"
    pid = entry.id if entry else re.sub(r"[^a-z0-9_-]+", "_", src.stem.lower())[:32] or "custom"

    if progress_cb:
        progress_cb(15, f"正在校验本地压缩包 {src.name}…")
    readme_text = ""
    with zipfile.ZipFile(src, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"压缩包损坏：{bad}")
        for name in zf.namelist():
            if name.upper().endswith("README") or name.upper().endswith("README.TXT"):
                readme_text = zf.read(name).decode("utf-8", errors="replace")
                break

    snapshot_iso, snapshot_date = parse_geofabrik_readme_snapshot(readme_text)
    snapshot_month = snapshot_date[:7] or "unknown"
    data_year = snapshot_date[:4]

    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    raw_dir = root / "raw" / "osm" / snapshot_month
    raw_dir.mkdir(parents=True, exist_ok=True)
    copied_zip = raw_dir / f"{pid}-{snapshot_month}-free.shp.zip"
    if src.resolve() != copied_zip.resolve():
        shutil.copy2(src, copied_zip)

    extract_dir = root / "normalized" / "osm" / snapshot_month / pid
    if progress_cb:
        progress_cb(55, f"正在解压 {region_name} ({snapshot_date or '日期未知'})…")
    extracted_files = safe_extract_zip(copied_zip, extract_dir)
    sha256_hex = compute_sha256(copied_zip)
    audit = inspect_shapefile_dir(extract_dir)

    metadata = {
        "dataset_id": f"osm-cn-{adcode}-{snapshot_month}",
        "kind": "osm_province",
        "province_id": pid,
        "region": region_name,
        "adcode": adcode,
        "data_year": data_year,
        "snapshot_month": snapshot_month,
        "snapshot_date": snapshot_date,
        "snapshot_iso": snapshot_iso,
        "snapshot_source": "geofabrik_readme" if snapshot_date else "unknown",
        "downloaded_at": _utc_now_iso(),
        "source": "local_import",
        "source_url": str(src),
        "crs": "EPSG:4326",
        "license": "ODbL-1.0",
        "attribution": OSM_ATTRIBUTION,
        "zip_path": str(copied_zip),
        "extract_dir": str(extract_dir),
        "size_bytes": copied_zip.stat().st_size,
        "sha256": sha256_hex,
        "extracted_file_count": len(extracted_files),
        "audit": {
            "status": audit["status"],
            "layer_count": audit["layer_count"],
            "issue_count": len(audit["issues"]),
        },
    }
    (extract_dir / "dataset_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if progress_cb:
        progress_cb(100, f"本地导入 {region_name} ({snapshot_date or '日期未知'}) 完成")
    return {"status": "ok", "metadata": metadata, "audit": audit, "output_path": str(extract_dir)}


def _export_geojson_to_shp(
    geojson_obj: dict[str, Any],
    out_shp_path: Path,
    crs_epsg: str | None = "EPSG:4326",
    crs_note: str | None = None,
) -> Path:
    """Export an administrative boundary GeoJSON FeatureCollection to Shapefile with UTF-8 `.cpg`.

    When `crs_epsg` is None (e.g. raw GCJ-02 coordinates), omits `.prj` instead of writing a
    misleading WGS-84 `.prj` and records `crs_note='GCJ-02'` in the attribute table.
    """
    import geopandas as gpd
    from shapely.geometry import shape
    from shapely.ops import unary_union

    note_val = crs_note or (crs_epsg or "GCJ-02")
    rows: list[dict[str, Any]] = []
    for feat in geojson_obj.get("features") or []:
        geom_dict = feat.get("geometry")
        if not geom_dict:
            continue
        geom = shape(geom_dict)
        if geom.is_empty:
            continue
        if geom.geom_type == "GeometryCollection":
            polys = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty]
            if not polys:
                continue
            geom = unary_union(polys)
        if geom.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        props = feat.get("properties") or {}
        rows.append({
            "adcode": str(props.get("adcode", "")),
            "name": str(props.get("name", "")),
            "level": str(props.get("level", "")),
            "data_year": DATAV_ADMIN_YEAR,
            "crs_note": note_val,
            "geometry": geom,
        })

    if not rows:
        raise ValueError("行政区划 GeoJSON 中未找到有效面状几何，无法导出 Shapefile。")

    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=crs_epsg)
    out_shp_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(out_shp_path, driver="ESRI Shapefile", encoding="utf-8")
    # Ensure explicit UTF-8 .cpg sidecar for ArcMap/ArcGIS Pro/QGIS
    out_shp_path.with_suffix(".cpg").write_text("UTF-8\n", encoding="ascii")
    if crs_epsg is None:
        out_shp_path.with_suffix(".prj").unlink(missing_ok=True)
    return out_shp_path


def download_admin_boundary(
    adcode: str = "100000",
    *,
    include_children: bool = True,
    crs_mode: str = "wgs84",
    export_format: str = "both",
    download_root: Path | None = None,
) -> dict[str, Any]:
    """Fetch 2021 DataV administrative boundary directly from upstream (never rehosted publicly).

    Supports safe GCJ-02 -> WGS-84 conversion (preserving Taiwan & distant maritime coords),
    GeoJSON and/or Shapefile (.shp + UTF-8 .cpg) export, and explicit year/approval labeling.
    """
    code = re.sub(r"[^0-9]", "", str(adcode or "100000"))[:6]
    if len(code) != 6:
        raise ValueError(f"无效的 6 位行政区划代码：{adcode}")

    clean_crs = "gcj02" if (crs_mode or "").strip().lower() == "gcj02" else "wgs84"
    clean_fmt = (export_format or "both").strip().lower()
    if clean_fmt not in ("geojson", "shp", "both"):
        clean_fmt = "both"

    urls = [f"{DATAV_BOUND_BASE}/{code}_full.json", f"{DATAV_BOUND_BASE}/{code}.json"] if include_children else [f"{DATAV_BOUND_BASE}/{code}.json"]
    raw_data: dict[str, Any] | None = None
    used_url = ""
    last_err: Exception | None = None
    for u in urls:
        try:
            resp = requests.get(u, headers={"User-Agent": USER_AGENT}, timeout=20)
            if resp.status_code == 200:
                raw_data = resp.json()
                used_url = u
                break
            last_err = RuntimeError(f"HTTP {resp.status_code}")
        except Exception as exc:
            last_err = exc
    if raw_data is None:
        raise RuntimeError(f"拉取行政区划 {code} 失败：{last_err}")

    if clean_crs == "wgs84":
        out_geojson = transform_geojson_gcj02_to_wgs84(raw_data)
        crs_label = "EPSG:4326"
    else:
        out_geojson = raw_data
        crs_label = "GCJ-02"

    # Determine friendly label
    prov = PROVINCE_BY_ADCODE.get(code)
    region_name = "中华人民共和国" if code == "100000" else (prov.name_zh if prov else f"行政区_{code}")
    suffix = "full" if used_url.endswith("_full.json") else "boundary"

    meta_header = {
        "dataset_id": f"admin-cn-{code}-{DATAV_ADMIN_YEAR}-{clean_crs}",
        "kind": "admin_boundary",
        "adcode": code,
        "region": region_name,
        "data_year": DATAV_ADMIN_YEAR,
        "baseline": DATAV_ADMIN_BASELINE,
        "approval_no": DATAV_APPROVAL_NO,
        "crs": crs_label,
        "source": "Aliyun DataV.GeoAtlas (Amap)",
        "source_url": used_url,
        "usage_notice": DATAV_USAGE_NOTICE,
        "downloaded_at": _utc_now_iso(),
        "feature_count": len(out_geojson.get("features") or []),
    }
    out_geojson["metadata"] = meta_header

    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    out_dir = root / "raw" / "admin" / DATAV_ADMIN_YEAR / f"{code}_{suffix}_{clean_crs}"
    out_dir.mkdir(parents=True, exist_ok=True)

    geojson_path: Path | None = None
    shp_path: Path | None = None

    if clean_fmt in ("geojson", "both"):
        geojson_path = out_dir / f"admin_{code}_{suffix}_{DATAV_ADMIN_YEAR}_{clean_crs}.geojson"
        geojson_path.write_text(json.dumps(out_geojson, ensure_ascii=False), encoding="utf-8")

    if clean_fmt in ("shp", "both"):
        shp_path = out_dir / f"admin_{code}_{suffix}_{DATAV_ADMIN_YEAR}_{clean_crs}.shp"
        _export_geojson_to_shp(
            out_geojson,
            shp_path,
            crs_epsg="EPSG:4326" if clean_crs == "wgs84" else None,
            crs_note="EPSG:4326" if clean_crs == "wgs84" else "GCJ-02",
        )

    meta_header["geojson_path"] = str(geojson_path) if geojson_path else None
    meta_header["shp_path"] = str(shp_path) if shp_path else None
    meta_header["output_dir"] = str(out_dir)
    (out_dir / "dataset_metadata.json").write_text(
        json.dumps(meta_header, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "status": "ok",
        "metadata": meta_header,
        "output_path": str(geojson_path or shp_path or out_dir),
        "output_dir": str(out_dir),
        "geojson_path": str(geojson_path) if geojson_path else None,
        "shp_path": str(shp_path) if shp_path else None,
    }


def list_local_downloads(download_root: Path | None = None) -> list[dict[str, Any]]:
    """Scan local immutable GIS download directory and return all registered datasets with year tags."""
    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    if not root.exists():
        return []
    items: list[dict[str, Any]] = []
    for meta_file in sorted(root.rglob("dataset_metadata.json")):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data["_meta_path"] = str(meta_file)
                items.append(data)
        except Exception:
            continue
    items.sort(key=lambda x: str(x.get("downloaded_at", "")), reverse=True)
    return items
