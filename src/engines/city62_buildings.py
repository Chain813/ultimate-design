"""Engine A2: Local 62-City Real-Floor Building Archive Scanner, Lazy GeoParquet Converter & Clipped Importer.

Designed strictly as a local/offline asset manager (never rehosted to public GitHub Releases)
for user-provided municipal building footprint + real integer `Floor` archives (e.g.
`E:\\资料\\全国62个城市模型，需要转换`). Supports:
  - Smart scanning & automatic deduplication of `.rar`, `.zip`, extracted directories, and `.parquet`
  - Auto-matching / highlighting the active project's city
  - Lazy on-demand conversion via native `7z.exe` / `UnRAR.exe` / `zipfile` -> fast GeoParquet cache
  - Sub-second bbox-clipped extraction into project `buildings` or 3D OSM context enrichment.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any
import uuid
import zipfile

import geopandas as gpd
import pandas as pd
import pyogrio
from shapely import make_valid

from src.config.paths import get_writable_gis_downloads_dir
from src.core.building_schema import (
    deduplicate_dataframe_columns_case_insensitive,
    normalize_building_dataframe,
)

logger = logging.getLogger("ultimateDESIGN.city62_buildings")

DEFAULT_CITY62_CANDIDATE_DIRS: tuple[str, ...] = (
    r"E:\资料\全国62个城市模型，需要转换",
    r"D:\资料\全国62个城市模型，需要转换",
)

FLOOR_COLUMN_CANDIDATES: tuple[str, ...] = ("floor", "floors", "storey", "storeys", "层数", "楼层", "flr")
HEIGHT_COLUMN_CANDIDATES: tuple[str, ...] = ("height_m", "height", "h", "elev", "elevation", "高度", "建筑高度")

# Non-building clutter suffixes to skip during directory scan
_IGNORED_SUFFIXES = frozenset({".skp", ".jpg", ".jpeg", ".png", ".gif", ".txt", ".md", ".pdf", ".doc", ".docx"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def find_rar_extractor() -> tuple[str, str] | None:
    """Locate an installed RAR5-capable CLI extractor on Windows/macOS/Linux."""
    candidates: list[tuple[str, str]] = [
        ("7z", r"C:\Program Files\7-Zip\7z.exe"),
        ("7z", r"C:\Program Files (x86)\7-Zip\7z.exe"),
        ("unrar", r"C:\Program Files\WinRAR\UnRAR.exe"),
        ("unrar", r"C:\Program Files (x86)\WinRAR\UnRAR.exe"),
    ]
    for kind in ("7z", "7zz", "unrar"):
        found = shutil.which(kind)
        if found:
            return ("7z" if kind.startswith("7z") else "unrar", found)
    for kind, path_str in candidates:
        if Path(path_str).is_file():
            return (kind, path_str)
    return None


def _extract_city_name(raw_stem: str) -> str:
    """Normalize archive/folder name like `长春建筑轮廓数据(1)` -> `长春`."""
    cleaned = re.sub(r"\(\d+\)$", "", raw_stem).strip()
    m = re.match(r"^([\u4e00-\u9fa5]{2,8}?)(?:市中心|建筑轮廓数据|建筑轮廓|建筑数据|建筑|白模|模型)", cleaned)
    if m:
        return m.group(1)
    m2 = re.match(r"^([\u4e00-\u9fa5]{2,8})", cleaned)
    if m2:
        return m2.group(1)
    return cleaned


def _city_cache_key(city_name: str) -> str:
    """Stable filesystem-safe cache basename preserving Chinese city name."""
    safe = re.sub(r'[<>:"/\\|?*\s]+', "_", city_name.strip())
    return safe or "city"


def get_city62_cache_dir(download_root: Path | None = None) -> Path:
    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    cdir = root / "city62_parquet"
    cdir.mkdir(parents=True, exist_ok=True)
    return cdir


def detect_default_city62_dir() -> str:
    for cand in DEFAULT_CITY62_CANDIDATE_DIRS:
        if Path(cand).is_dir():
            return cand
    return ""


def scan_city62_catalog(
    source_dir: str | Path | None = None,
    *,
    download_root: Path | None = None,
    active_city_hint: str = "",
) -> dict[str, Any]:
    """Scan local 62-city building archive directory, deduplicate copies, and merge Parquet cache status."""
    src_str = str(source_dir or "").strip() or detect_default_city62_dir()
    cache_dir = get_city62_cache_dir(download_root)
    extractor = find_rar_extractor()

    # Load already-converted Parquet caches first so cached cities work even if source_dir is moved
    cached_by_city: dict[str, dict[str, Any]] = {}
    for meta_f in sorted(cache_dir.glob("*.meta.json")):
        try:
            meta = json.loads(meta_f.read_text(encoding="utf-8"))
            cname = str(meta.get("city") or "").strip()
            pq_path = Path(str(meta.get("parquet_path") or ""))
            if cname and pq_path.is_file():
                cached_by_city[cname] = meta
        except Exception:
            continue

    entries_by_city: dict[str, dict[str, Any]] = {}
    src_path = Path(src_str) if src_str else None
    source_exists = bool(src_path and src_path.is_dir())

    if source_exists and src_path is not None:
        raw_items: list[tuple[int, str, str, Path, int]] = []
        for child in sorted(src_path.iterdir(), key=lambda p: p.name):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                shp_list = list(child.rglob("*.shp"))
                if not shp_list:
                    continue
                city = _extract_city_name(child.name)
                size_b = sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
                # Priority 3 = already unpacked dir (highest)
                raw_items.append((3, city, "dir", child, size_b))
            elif child.is_file():
                suf = child.suffix.lower()
                if suf in _IGNORED_SUFFIXES:
                    continue
                if suf not in (".rar", ".zip", ".parquet", ".shp", ".gpkg", ".geojson"):
                    continue
                city = _extract_city_name(child.stem)
                is_dup_copy = bool(re.search(r"\(\d+\)$", child.stem))
                prio = 4 if suf == ".parquet" else (2 if suf in (".zip", ".shp", ".gpkg") else 1)
                if is_dup_copy:
                    prio -= 1
                raw_items.append((prio, city, suf.lstrip("."), child, child.stat().st_size))

        # Deduplicate per city: keep highest priority, break ties by larger file size
        for prio, city, fmt, path_obj, size_b in raw_items:
            prev = entries_by_city.get(city)
            if prev is None or (prio, size_b) > (prev["_prio"], prev["source_size_bytes"]):
                entries_by_city[city] = {
                    "_prio": prio,
                    "city": city,
                    "source_format": fmt,
                    "source_path": str(path_obj),
                    "source_name": path_obj.name,
                    "source_size_bytes": size_b,
                    "approx_mb": round(size_b / (1024 * 1024), 1),
                }

    # Merge any cached-only cities not in source_dir
    for cname, meta in cached_by_city.items():
        if cname not in entries_by_city:
            entries_by_city[cname] = {
                "_prio": 5,
                "city": cname,
                "source_format": "parquet",
                "source_path": str(meta.get("parquet_path")),
                "source_name": Path(str(meta.get("parquet_path"))).name,
                "source_size_bytes": int(meta.get("parquet_size_bytes") or 0),
                "approx_mb": round(int(meta.get("parquet_size_bytes") or 0) / (1024 * 1024), 1),
            }

    hint_clean = re.sub(r"[市省区县\s]", "", str(active_city_hint or ""))
    cities_out: list[dict[str, Any]] = []
    for cname, item in entries_by_city.items():
        item.pop("_prio", None)
        cmeta = cached_by_city.get(cname)
        matched = bool(hint_clean and (cname in hint_clean or hint_clean in cname))
        item["cached"] = bool(cmeta)
        item["parquet_path"] = cmeta.get("parquet_path") if cmeta else None
        item["feature_count"] = int(cmeta.get("feature_count") or 0) if cmeta else None
        item["bbox"] = cmeta.get("bbox") if cmeta else None
        item["mean_floor"] = cmeta.get("mean_floor") if cmeta else None
        item["recommended"] = matched
        cities_out.append(item)

    # Sort recommended city first, then cached cities, then alphabetical Chinese name
    cities_out.sort(key=lambda x: (not x["recommended"], not x["cached"], x["city"]))

    return {
        "status": "ok",
        "source_dir": src_str,
        "source_exists": source_exists,
        "cache_dir": str(cache_dir),
        "rar_extractor": extractor[0] if extractor else None,
        "rar_extractor_path": extractor[1] if extractor else None,
        "city_count": len(cities_out),
        "cached_count": sum(1 for c in cities_out if c["cached"]),
        "cities": cities_out,
        "license_notice": "本地 62 城建筑白模（含真实整数楼层 Floor，约 2018–2020 基线）仅限本机/院系内部教学研究离线使用，不对外公开再分发。",
    }


_MAX_ARCHIVE_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB bomb cap


def _replace_atomic_retry(src: Path, dst: Path, retries: int = 5) -> None:
    for i in range(retries):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if i == retries - 1:
                raise
            time.sleep(0.15 * (i + 1))


def _assert_safe_member_path(member_name: str, out_dir: Path) -> Path:
    norm = member_name.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or re.match(r"^[a-zA-Z]:", norm):
        raise ValueError(f"检测到压缩包绝对路径越界风险：{member_name}")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"检测到压缩包目录穿越风险 (..)：{member_name}")
    resolved_root = out_dir.resolve()
    target = (resolved_root / "/".join(parts)).resolve()
    if target != resolved_root and resolved_root not in target.parents:
        raise ValueError(f"检测到压缩包路径越界风险：{member_name}")
    return target


def _safe_extract_zip_gbk(
    zip_path: Path,
    out_dir: Path,
    *,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    """Safely extract ZIP archives with GBK/GB18030 Chinese filename fallback & Zip-Slip/Bomb guards."""
    out_dir.mkdir(parents=True, exist_ok=True)
    total_size = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if check_cancelled:
                check_cancelled()
            raw_name = info.filename
            if not (info.flag_bits & 0x800):
                try:
                    raw_name = raw_name.encode("cp437").decode("gb18030")
                except Exception:
                    pass
            target = _assert_safe_member_path(raw_name, out_dir)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total_size += int(info.file_size or 0)
            if total_size > _MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValueError(f"压缩包解压体积超过 2 GB 安全上限：{zip_path.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_f, target.open("wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)


def _preflight_rar_archive(kind: str, exe: str, rar_path: Path, out_dir: Path) -> None:
    """Validate all archive member paths & uncompressed size BEFORE extraction (blocks traversal & bombs)."""
    if kind == "7z":
        cmd = [exe, "l", "-slt", "-sccUTF-8", "-p-", str(rar_path)]
    else:
        cmd = [exe, "lb", "-p-", str(rar_path)]
    res = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or f"exit={res.returncode}").strip()[:240]
        raise RuntimeError(f"预检压缩包 {rar_path.name} 失败：{err}")

    total_size = 0
    if kind == "7z":
        in_entries = False
        for line in res.stdout.splitlines():
            s = line.strip()
            if s == "----------":
                in_entries = True
                continue
            if not in_entries:
                continue
            if s.startswith("Path = "):
                member = s[7:].strip()
                if member:
                    _assert_safe_member_path(member, out_dir)
            elif s.startswith("Size = "):
                val = s[7:].strip()
                if val.isdigit():
                    total_size += int(val)
                    if total_size > _MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                        raise ValueError(f"压缩包 {rar_path.name} 解压体积超过 2 GB 安全上限。")
    else:
        for line in res.stdout.splitlines():
            member = line.strip()
            if member:
                _assert_safe_member_path(member, out_dir)


def _extract_rar_safely(
    rar_path: Path,
    out_dir: Path,
    *,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    extractor = find_rar_extractor()
    if extractor is None:
        raise RuntimeError(
            "未检测到本机 RAR 解压工具（7-Zip 或 WinRAR）。请安装免费开源的 7-Zip（https://www.7-zip.org/），"
            "或先手动解压为 .shp/.zip 后再导入。"
        )
    kind, exe = extractor
    out_dir.mkdir(parents=True, exist_ok=True)
    # 1. Pre-extraction member path & bomb audit (before writing any files!)
    _preflight_rar_archive(kind, exe, rar_path, out_dir)

    if kind == "7z":
        cmd = [exe, "x", "-y", "-p-", "-sccUTF-8", f"-o{out_dir}", str(rar_path)]
    else:
        cmd = [exe, "x", "-y", "-o+", "-p-", str(rar_path), str(out_dir) + os.sep]

    # Redirect output to a temp file (NOT OS pipes) to eliminate 4 KB pipe-buffer deadlocks completely!
    with tempfile.TemporaryFile(mode="w+b") as log_fp:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log_fp, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 180.0
        try:
            while proc.poll() is None:
                if check_cancelled:
                    check_cancelled()
                if time.monotonic() > deadline:
                    proc.kill()
                    proc.wait(timeout=5)
                    raise TimeoutError(f"解压 {rar_path.name} 超时（>180s）。")
                time.sleep(0.15)
        except BaseException:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
            raise
        if proc.returncode != 0:
            log_fp.seek(0)
            err_txt = log_fp.read(4096).decode("utf-8", errors="replace").strip()[-240:]
            raise RuntimeError(f"解压 {rar_path.name} 失败：{err_txt or f'exit={proc.returncode}'}")


def _normalize_city_buildings_gdf(
    gdf: gpd.GeoDataFrame,
    city_name: str,
    floor_height_m: float = 3.2,
) -> gpd.GeoDataFrame:
    """Standardize a municipal building layer into clean WGS-84 EPSG:4326 with `floor` & `height_m`."""
    if gdf is None or len(gdf) == 0:
        raise ValueError(f"{city_name} 建筑矢量为空。")

    gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
    if len(gdf) == 0:
        raise ValueError(f"{city_name} 未包含有效几何要素。")

    # Repair invalid polygons & drop non-polygonal or non-finite geometries
    gdf["geometry"] = gdf.geometry.apply(lambda g: g if g.is_valid else make_valid(g))
    gdf = gdf[
        gdf.geometry.notna()
        & (~gdf.geometry.is_empty)
        & gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
    ].copy()
    if len(gdf) == 0:
        raise ValueError(f"{city_name} 未包含有效的建筑多边形要素。")

    # Reproject to EPSG:4326 only when CRS is known; refuse poisoning cache with unreferenced meters!
    b = gdf.total_bounds
    if not all(math.isfinite(float(v)) for v in b):
        raise ValueError(f"{city_name} 建筑坐标包含 NaN/Inf 非法数值。")
    looks_wgs84 = (-180.5 <= b[0] <= 180.5 and -90.5 <= b[1] <= 90.5 and -180.5 <= b[2] <= 180.5 and -90.5 <= b[3] <= 90.5)
    if looks_wgs84:
        gdf = gdf.set_crs("EPSG:4326", allow_override=True)
    elif gdf.crs is not None:
        if gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs("EPSG:4326")
    else:
        raise ValueError(f"{city_name} 缺少 .prj 坐标系定义且坐标非 WGS-84 经纬度（bounds={b.tolist()}），无法安全入库。")

    gdf, _norm_report = deduplicate_dataframe_columns_case_insensitive(gdf, fold_building_aliases=True)

    col_lower = {c.lower(): c for c in gdf.columns if c != "geometry"}
    floor_col = next((col_lower[k] for k in FLOOR_COLUMN_CANDIDATES if k in col_lower), None)
    height_col = next((col_lower[k] for k in HEIGHT_COLUMN_CANDIDATES if k in col_lower), None)

    fh = max(2.4, min(5.0, float(floor_height_m or 3.2)))
    if floor_col is not None:
        raw_flr = pd.to_numeric(gdf[floor_col], errors="coerce")
        valid_flr_mask = raw_flr.notna() & (raw_flr > 0.0) & (raw_flr <= 180.0)
        floors = raw_flr.where(valid_flr_mask, 3.0).round().clip(lower=1.0, upper=180.0).astype(int)
        floor_est_flags = ~valid_flr_mask
        if height_col is not None:
            raw_h = pd.to_numeric(gdf[height_col], errors="coerce")
            valid_h_mask = raw_h.notna() & (raw_h >= 2.5) & (raw_h <= 650.0)
            heights = raw_h.where(valid_h_mask, floors * fh).round(2)
            est_flags = (~valid_flr_mask) & (~valid_h_mask)
            methods = [
                "city62_height" if vh else ("city62_floor" if vf else "city62_default")
                for vh, vf in zip(valid_h_mask.tolist(), valid_flr_mask.tolist())
            ]
        else:
            heights = (floors * fh).round(2)
            est_flags = ~valid_flr_mask
            methods = ["city62_floor" if vf else "city62_default" for vf in valid_flr_mask.tolist()]
        conf_vals = est_flags.map(lambda is_est: 0.35 if is_est else 0.90).values
    elif height_col is not None:
        raw_h = pd.to_numeric(gdf[height_col], errors="coerce")
        valid_h_mask = raw_h.notna() & (raw_h >= 2.5) & (raw_h <= 650.0)
        heights = raw_h.where(valid_h_mask, 12.0).round(2)
        floors = (heights / fh).round().clip(lower=1.0, upper=180.0).astype(int)
        est_flags = ~valid_h_mask
        floor_est_flags = pd.Series([True] * len(gdf), index=gdf.index, dtype=bool)
        methods = ["city62_height" if vh else "city62_default" for vh in valid_h_mask.tolist()]
        conf_vals = est_flags.map(lambda is_est: 0.35 if is_est else 0.85).values
    else:
        floors = pd.Series([3] * len(gdf), index=gdf.index, dtype=int)
        heights = pd.Series([round(3 * fh, 2)] * len(gdf), index=gdf.index, dtype=float)
        est_flags = pd.Series([True] * len(gdf), index=gdf.index, dtype=bool)
        floor_est_flags = pd.Series([True] * len(gdf), index=gdf.index, dtype=bool)
        methods = ["city62_default"] * len(gdf)
        conf_vals = [0.35] * len(gdf)

    out = gpd.GeoDataFrame(
        {
            "bldg_id": range(1, len(gdf) + 1),
            "floor": floors.values,
            "height_m": heights.values,
            "height_estimated": est_flags.values,
            "floor_estimated": floor_est_flags.values,
            "height_method": methods,
            "height_confidence": conf_vals,
            "height_source": "city62_local",
            "city": city_name,
            "data_source": "city62_local",
            "data_year": "2018-2020",
            "geometry": gdf.geometry.values,
        },
        geometry="geometry",
        crs="EPSG:4326",
    )
    return out


def convert_city62_to_parquet(
    city_name: str,
    *,
    source_dir: str | Path | None = None,
    download_root: Path | None = None,
    floor_height_m: float = 3.2,
    force: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Lazily unpack and convert one city from the 62-city archive into a cached GeoParquet file."""
    cat = scan_city62_catalog(source_dir=source_dir, download_root=download_root)
    target = next((c for c in cat["cities"] if c["city"] == city_name), None)
    if target is None:
        raise ValueError(f"在 62 城目录中未找到城市：{city_name}")

    cache_dir = get_city62_cache_dir(download_root)
    key = _city_cache_key(city_name)
    pq_path = cache_dir / f"{key}.parquet"
    meta_path = cache_dir / f"{key}.meta.json"

    if not force and pq_path.is_file() and meta_path.is_file():
        try:
            cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if progress_cb:
                progress_cb(100, f"{city_name} 已命中本地 GeoParquet 缓存（{cached_meta.get('feature_count', 0):,} 栋）")
            return {"status": "ok", "from_cache": True, "metadata": cached_meta, "parquet_path": str(pq_path)}
        except Exception:
            pass

    if check_cancelled:
        check_cancelled()

    src_path = Path(str(target["source_path"]))
    fmt = str(target["source_format"]).lower()
    if progress_cb:
        progress_cb(15, f"正在解包读取 {city_name} ({src_path.name})…")

    with tempfile.TemporaryDirectory(prefix="ud_city62_") as tmp:
        tmp_dir = Path(tmp)
        vector_paths: list[Path] = []
        if fmt == "parquet":
            vector_paths = [src_path]
        elif fmt in ("shp", "gpkg", "geojson"):
            vector_paths = [src_path]
        elif fmt == "dir":
            vector_paths = sorted(src_path.rglob("*.shp"), key=lambda p: p.stat().st_size, reverse=True)
        elif fmt == "zip":
            _safe_extract_zip_gbk(src_path, tmp_dir, check_cancelled=check_cancelled)
            vector_paths = sorted(tmp_dir.rglob("*.shp"), key=lambda p: p.stat().st_size, reverse=True)
        elif fmt == "rar":
            _extract_rar_safely(src_path, tmp_dir, check_cancelled=check_cancelled)
            vector_paths = sorted(tmp_dir.rglob("*.shp"), key=lambda p: p.stat().st_size, reverse=True)

        vector_paths = [vp for vp in vector_paths if vp.is_file()]
        if not vector_paths:
            raise ValueError(f"{city_name} 压缩包中未找到有效的 .shp 建筑矢量文件。")

        if check_cancelled:
            check_cancelled()
        if progress_cb:
            progress_cb(55, f"正在标准化 {city_name} 坐标系与楼层属性（{len(vector_paths)} 个矢量文件）…")

        norm_parts: list[gpd.GeoDataFrame] = []
        for vp in vector_paths:
            if check_cancelled:
                check_cancelled()
            raw_gdf = gpd.read_parquet(vp) if fmt == "parquet" else pyogrio.read_dataframe(vp)
            if raw_gdf is not None and len(raw_gdf) > 0:
                norm_parts.append(_normalize_city_buildings_gdf(raw_gdf, city_name, floor_height_m=floor_height_m))
        if not norm_parts:
            raise ValueError(f"{city_name} 建筑矢量为空。")
        norm_gdf = (
            norm_parts[0]
            if len(norm_parts) == 1
            else gpd.GeoDataFrame(pd.concat(norm_parts, ignore_index=True), geometry="geometry", crs="EPSG:4326")
        )
        norm_gdf["bldg_id"] = range(1, len(norm_gdf) + 1)

        if check_cancelled:
            check_cancelled()
        if progress_cb:
            progress_cb(85, f"正在写入高速 GeoParquet 缓存（{len(norm_gdf):,} 栋）…")

        tmp_pq = cache_dir / f"{key}.{uuid.uuid4().hex[:8]}.parquet.tmp"
        try:
            norm_gdf.to_parquet(
                tmp_pq,
                index=False,
                compression="snappy",
                schema_version="1.1.0",
                write_covering_bbox=True,
            )
            _replace_atomic_retry(tmp_pq, pq_path)
        finally:
            tmp_pq.unlink(missing_ok=True)

    b = norm_gdf.total_bounds
    bbox_clean = [round(float(v), 6) if math.isfinite(float(v)) else 0.0 for v in b]
    non_est = norm_gdf[~norm_gdf["height_estimated"].astype(bool)]
    valid_flr = norm_gdf[~norm_gdf["floor_estimated"].astype(bool)]
    mean_floor_val = round(float(valid_flr["floor"].mean()), 2) if len(valid_flr) > 0 else None
    max_floor_val = int(valid_flr["floor"].max()) if len(valid_flr) > 0 else None
    mean_height_val = round(float(non_est["height_m"].mean()), 2) if len(non_est) > 0 else None
    meta = {
        "city": city_name,
        "source_path": str(src_path),
        "parquet_path": str(pq_path),
        "parquet_size_bytes": pq_path.stat().st_size,
        "feature_count": int(len(norm_gdf)),
        "valid_floor_count": int(len(valid_flr)),
        "valid_height_count": int(len(non_est)),
        "estimated_height_count": int(len(norm_gdf) - len(non_est)),
        "mean_floor": mean_floor_val,
        "max_floor": max_floor_val,
        "mean_height_m": mean_height_val,
        "bbox": bbox_clean,
        "crs": "EPSG:4326",
        "data_year": "2018-2020",
        "converted_at": _utc_now_iso(),
    }
    tmp_meta = cache_dir / f"{key}.{uuid.uuid4().hex[:8]}.meta.tmp"
    try:
        tmp_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        _replace_atomic_retry(tmp_meta, meta_path)
    finally:
        tmp_meta.unlink(missing_ok=True)
    if progress_cb:
        progress_cb(100, f"{city_name} 转换缓存完成（{meta['feature_count']:,} 栋，均值 {meta['mean_floor']} 层）")
    return {"status": "ok", "from_cache": False, "metadata": meta, "parquet_path": str(pq_path)}


def extract_city62_for_bbox(
    city_names: list[str],
    bbox: tuple[float, float, float, float] | None = None,
    *,
    source_dir: str | Path | None = None,
    download_root: Path | None = None,
    floor_height_m: float = 3.2,
    max_buildings: int = 120000,
    include_geojson: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Lazily convert selected cities (if not cached), clip to project bbox, and export GeoJSON."""
    clean_cities = list(dict.fromkeys(str(c).strip() for c in city_names if str(c).strip()))
    if not clean_cities:
        raise ValueError("请至少勾选 1 个城市。")
    if bbox is not None:
        if len(bbox) != 4 or not all(math.isfinite(float(v)) for v in bbox) or float(bbox[0]) >= float(bbox[2]) or float(bbox[1]) >= float(bbox[3]):
            raise ValueError("裁切 bbox 坐标无效（min_lon < max_lon 且 min_lat < max_lat）。")

    frames: list[gpd.GeoDataFrame] = []
    city_metas: list[dict[str, Any]] = []
    norm_warnings: list[str] = []
    norm_conflict_count = 0
    total = len(clean_cities)

    for idx, cname in enumerate(clean_cities, start=1):
        if check_cancelled:
            check_cancelled()
        base_pct = int(((idx - 1) / total) * 75)

        def _sub(pct: int, msg: str, _i: int = idx, _b: int = base_pct) -> None:
            if progress_cb:
                progress_cb(min(78, _b + int(pct * 0.75 / total)), f"[{_i}/{total}] {msg}")

        conv = convert_city62_to_parquet(
            cname,
            source_dir=source_dir,
            download_root=download_root,
            floor_height_m=floor_height_m,
            progress_cb=_sub,
            check_cancelled=check_cancelled,
        )
        pq_path = Path(conv["parquet_path"])
        city_metas.append(conv["metadata"])

        if bbox is not None:
            try:
                sub_gdf = gpd.read_parquet(pq_path, bbox=bbox)
            except ValueError:
                full_gdf = gpd.read_parquet(pq_path)
                sub_gdf = full_gdf.cx[bbox[0] : bbox[2], bbox[1] : bbox[3]].copy()
        else:
            sub_gdf = gpd.read_parquet(pq_path)
        if len(sub_gdf) > 0:
            # Normalize legacy caches (which may contain both `floor`/`Floor` or `height_m`/`Height`).
            sub_gdf, rep = normalize_building_dataframe(
                sub_gdf,
                floor_height_m=floor_height_m,
                default_source="city62_local",
                default_year="2018-2020",
            )
            if rep["warnings"]:
                norm_warnings.extend(rep["warnings"])
                norm_conflict_count += int(rep["conflict_count"])
            frames.append(sub_gdf)

    if not frames:
        raise ValueError(
            f"已选城市（{'、'.join(clean_cities)}）在当前项目裁切范围内未命中任何建筑（请核对所选城市是否与当前项目所在城市一致）。"
        )

    if check_cancelled:
        check_cancelled()
    merged = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    if len(merged) > max_buildings:
        merged = merged.iloc[:max_buildings].copy()
    merged["bldg_id"] = range(1, len(merged) + 1)

    root = Path(download_root) if download_root else get_writable_gis_downloads_dir()
    out_dir = root / "city62_exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    label = "_".join(_city_cache_key(c) for c in clean_cities[:3])
    out_geojson = out_dir / f"city62_{label}_{stamp}_{uuid.uuid4().hex[:6]}.geojson"
    if check_cancelled:
        check_cancelled()
    if progress_cb:
        progress_cb(90, f"正在导出 {len(merged):,} 栋建筑 GeoJSON…")
    merged.to_file(out_geojson, driver="GeoJSON")

    est_series = merged["height_estimated"].astype(bool) if "height_estimated" in merged.columns else pd.Series([False] * len(merged))
    fest_series = merged["floor_estimated"].astype(bool) if "floor_estimated" in merged.columns else est_series
    obs_h = merged.loc[~est_series, "height_m"].dropna() if "height_m" in merged.columns else pd.Series(dtype=float)
    obs_f = merged.loc[~fest_series, "floor"].dropna() if "floor" in merged.columns else pd.Series(dtype=float)
    valid_h_cnt = int(len(obs_h))
    valid_f_cnt = int(len(obs_f))
    est_cnt = int(est_series.sum())

    summary = {
        "cities": clean_cities,
        "building_count": int(len(merged)),
        "valid_floor_count": valid_f_cnt,
        "valid_height_count": valid_h_cnt,
        "estimated_height_count": est_cnt,
        "derived_floor_count": int((fest_series & (~est_series)).sum()),
        "mean_floor": round(float(obs_f.mean()), 2) if valid_f_cnt > 0 else None,
        "max_floor": int(round(float(obs_f.max()))) if valid_f_cnt > 0 else None,
        "mean_height_m": round(float(obs_h.mean()), 2) if valid_h_cnt > 0 else None,
        "max_height_m": round(float(obs_h.max()), 2) if valid_h_cnt > 0 else None,
        "floor_height_m": max(2.4, min(5.0, float(floor_height_m or 3.2))),
        "bbox": [round(float(v), 6) for v in bbox] if bbox else [round(float(v), 6) for v in merged.total_bounds],
        "output_path": str(out_geojson),
        "data_year": "2018-2020",
        "city_metas": city_metas,
        "normalization_conflict_count": norm_conflict_count,
        "normalization_warnings": norm_warnings,
    }
    res: dict[str, Any] = {
        "status": "ok",
        "summary": summary,
        "output_path": str(out_geojson),
    }
    if include_geojson:
        res["geojson"] = json.loads(out_geojson.read_text(encoding="utf-8"))
    return res
