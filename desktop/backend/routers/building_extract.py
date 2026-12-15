"""3D Building Footprint & Height Extraction Router (Engines A1, A2, C + Rust Acceleration).

Exposes authenticated `/api/v1/building-extract/*` endpoints:
  - A1: GlobalBuildingAtlas (Zhu et al., 2025, ESSD) cloud-native HTTP Range GeoParquet extractor
  - A2: Local 62-City real-floor archive scanner, lazy GeoParquet converter & clipped importer
  - C:  Single-image remote-sensing / drone orthophoto extraction (SegFormer-B0 / Rust-accelerated MBI
        + shadow-length photogrammetry + optional GBA 2025 prior calibration)
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
from pathlib import Path
import re
from typing import Any
import uuid

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile

from desktop.backend.deps import verify_session_token
from desktop.backend.job_manager import JobContext, get_job_manager
from src.config.paths import get_writable_gis_downloads_dir
from src.core.runtime_adapter import clear_all_caches, get_active_project_id

logger = logging.getLogger("ultimateDESIGN.backend.building_extract")

router = APIRouter(
    prefix="/api/v1/building-extract",
    tags=["building-extract"],
    dependencies=[Depends(verify_session_token)],
)

VALID_TARGET_MODES = frozenset({"project_buildings", "osm_context_enrich", "export_only"})
ALLOWED_IMAGERY_EXTS = frozenset({".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp", ".webp"})


def _resolve_root(raw: Any) -> Path | None:
    s = str(raw or "").strip()
    if not s:
        return None
    p = Path(s)
    if p.exists() and not p.is_dir():
        raise HTTPException(status_code=422, detail=f"下载存储目录路径无效（指向已存在的文件）：{s}")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"下载存储目录不可写入：{s}（{exc}）") from exc
    return p


def _parse_float(
    raw: Any,
    default: float,
    *,
    min_v: float,
    max_v: float,
    field: str,
) -> float:
    if raw is None or raw == "":
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"参数 {field} 必须是有效数值。") from exc
    if not math.isfinite(val):
        raise HTTPException(status_code=422, detail=f"参数 {field} 不能为 NaN 或无穷大。")
    return max(min_v, min(max_v, val))


def _parse_optional_float(
    raw: Any,
    *,
    min_v: float,
    max_v: float,
    field: str,
) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"参数 {field} 必须是有效数值。") from exc
    if not math.isfinite(val):
        raise HTTPException(status_code=422, detail=f"参数 {field} 不能为 NaN 或无穷大。")
    if val < min_v or val > max_v:
        raise HTTPException(status_code=422, detail=f"参数 {field} 超出合法区间 [{min_v}, {max_v}]。")
    return val


def _parse_int(
    raw: Any,
    default: int,
    *,
    min_v: int,
    max_v: int,
    field: str,
) -> int:
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"参数 {field} 必须是有效整数。") from exc
    return max(min_v, min(max_v, val))


def _dedup_cities(raw_cities: Any) -> list[str]:
    if not isinstance(raw_cities, list) or not raw_cities:
        raise HTTPException(status_code=400, detail="请至少勾选 1 个城市。")
    seen: set[str] = set()
    cities: list[str] = []
    for item in raw_cities:
        c = str(item or "").strip()
        if c and c not in seen:
            seen.add(c)
            cities.append(c)
    if not cities or len(cities) > 65:
        raise HTTPException(status_code=400, detail="城市勾选数量无效（需 1–65 个）。")
    return cities


def _expand_bbox_meters(
    bbox: tuple[float, float, float, float],
    buffer_m: float,
) -> tuple[float, float, float, float]:
    buf = max(0.0, min(5000.0, float(buffer_m or 0.0)))
    if buf <= 0.0:
        return bbox
    min_lon, min_lat, max_lon, max_lat = bbox
    mid_lat = max(-85.0, min(85.0, 0.5 * (min_lat + max_lat)))
    dlat = buf / 111132.95
    dlon = buf / (111319.49 * max(0.05, math.cos(math.radians(mid_lat))))
    return (
        max(-180.0, min_lon - dlon),
        max(-90.0, min_lat - dlat),
        min(180.0, max_lon + dlon),
        min(90.0, max_lat + dlat),
    )


def _parse_bbox_arg(raw: Any) -> tuple[float, float, float, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise HTTPException(status_code=422, detail="bbox 必须为 [min_lon, min_lat, max_lon, max_lat] 四元数组。")
    try:
        vals = tuple(float(v) for v in raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="bbox 坐标必须是有效数值。") from exc
    if not all(math.isfinite(v) for v in vals):
        raise HTTPException(status_code=422, detail="bbox 坐标不能为 NaN 或无穷大。")
    min_lon, min_lat, max_lon, max_lat = vals
    if not (-180.0 <= min_lon < max_lon <= 180.0 and -90.0 <= min_lat < max_lat <= 90.0):
        raise HTTPException(
            status_code=422,
            detail="bbox 必须是合法的 WGS-84 经纬度范围（经度 -180~180，纬度 -90~90，且 min < max）。",
        )
    return (min_lon, min_lat, max_lon, max_lat)


def _apply_extracted_buildings_to_project(
    *,
    geojson_path: str | Path,
    target_mode: str,
    proj_id: str,
    source_label: str,
    data_year: str,
    snapshot_date: str,
    region_name: str,
    attribution: str,
    buffer_m: float | None = None,
) -> dict[str, Any]:
    """Import extracted GeoJSON into Domain 1 `buildings` or Domain 2 `osm_context_buildings`."""
    if target_mode == "export_only":
        return {"imported": False, "target_mode": target_mode}

    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if target_mode == "project_buildings":
        res = engine.ingest_local_file("buildings", str(geojson_path), project_id=proj_id)
        clear_all_caches()
        return {
            "imported": True,
            "target_mode": target_mode,
            "ingest": res,
            "project_version": engine.get_project_version(proj_id),
        }

    # target_mode == "osm_context_enrich"
    meta = engine.enrich_osm_context_buildings(
        geojson_path,
        source_label=source_label,
        data_year=data_year,
        snapshot_date=snapshot_date,
        region_name=region_name,
        attribution=attribution,
        buffer_m=buffer_m,
        project_id=proj_id,
    )
    clear_all_caches()
    return {
        "imported": True,
        "target_mode": target_mode,
        "context": meta,
        "project_version": meta.get("project_version"),
    }


@router.get("/status")
def get_building_extract_status() -> dict[str, Any]:
    """Report Rust kernel availability, active project bbox/city, 62-city archive auto-detection, and GBA metadata."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.engines.city62_buildings import detect_default_city62_dir, find_rar_extractor
    from src.engines.gba_buildings import GBA_CITATION, GBA_DATA_YEAR, GBA_LICENSE
    from src.engines.rs_imagery_extractor import get_rs_kernel_status

    proj_id = get_active_project_id()
    project_bbox: list[float] | None = None
    active_city = ""
    active_name = ""
    try:
        engine = get_spatial_engine_v2()
        b = engine.get_project_bbox(proj_id)
        if b is not None:
            project_bbox = [round(v, 6) for v in b]
        info = engine.get_active_project() or {}
        active_city = str(info.get("city") or "")
        active_name = str(info.get("name") or "")
    except Exception as exc:
        logger.debug("Unable to read active project bbox/info: %s", exc)

    rar_info = find_rar_extractor()
    torch_device = "cpu"
    try:
        import torch

        torch_device = "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        pass

    return {
        "status": "ok",
        "rust_kernel": get_rs_kernel_status(),
        "default_city62_dir": detect_default_city62_dir(),
        "rar_extractor": rar_info[0] if rar_info else None,
        "rar_extractor_path": rar_info[1] if rar_info else None,
        "project_id": proj_id,
        "project_name": active_name,
        "active_city": active_city,
        "project_bbox": project_bbox,
        "torch_device": torch_device,
        "gba": {
            "data_year": GBA_DATA_YEAR,
            "license": GBA_LICENSE,
            "citation": GBA_CITATION,
        },
    }


# ═══════════════════════════════════════════════════════════════════════════════
# Engine A1: GlobalBuildingAtlas (Zhu et al., 2025, ESSD)
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/gba/extract")
def extract_gba_buildings_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Submit an async job to extract 3D LoD1 buildings from GlobalBuildingAtlas 2025 for the active project or bbox."""
    target_mode = str(payload.get("target_mode") or "osm_context_enrich").strip().lower()
    if target_mode not in VALID_TARGET_MODES:
        raise HTTPException(status_code=422, detail=f"无效的导入目标 target_mode：{target_mode}")

    explicit_bbox = _parse_bbox_arg(payload.get("bbox"))
    buffer_m = _parse_float(payload.get("buffer_m"), 500.0, min_v=0.0, max_v=3000.0, field="buffer_m")
    floor_height_m = _parse_float(payload.get("floor_height_m"), 3.2, min_v=2.4, max_v=5.0, field="floor_height_m")
    max_buildings = _parse_int(payload.get("max_buildings"), 50000, min_v=500, max_v=80000, field="max_buildings")
    root = _resolve_root(payload.get("download_root"))
    proj_id = get_active_project_id()

    if explicit_bbox is not None:
        query_bbox = _expand_bbox_meters(explicit_bbox, buffer_m)
    else:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        base_bbox = get_spatial_engine_v2().get_project_bbox(proj_id)
        if base_bbox is None:
            raise HTTPException(
                status_code=422,
                detail="当前项目尚未导入红线或底图，无法自动定位提取范围；请先导入红线或在参数中传入 bbox。",
            )
        query_bbox = _expand_bbox_meters(base_bbox, buffer_m)

    if (query_bbox[2] - query_bbox[0]) > 0.25 or (query_bbox[3] - query_bbox[1]) > 0.25:
        raise HTTPException(
            status_code=422,
            detail="单次 GlobalBuildingAtlas 2025 提取跨度超过 0.25°（约 25 km），请减小缓冲半径或缩小研究范围。",
        )

    def _worker(ctx: JobContext) -> dict[str, Any]:
        from src.engines.gba_buildings import (
            GBA_CITATION,
            GBA_DATA_YEAR,
            query_gba_buildings_for_bbox,
            save_gba_extraction,
        )

        ctx.update(progress=2, message=f"正在按外扩 {int(buffer_m)} m 请求 GlobalBuildingAtlas (2025, ESSD) 3D 建筑…")
        res = query_gba_buildings_for_bbox(
            query_bbox,
            floor_height_m=floor_height_m,
            max_buildings=max_buildings,
            progress_cb=lambda pct, msg: ctx.update(progress=min(92, pct), message=msg, log=msg),
            check_cancelled=ctx.check_cancelled,
        )
        if res["summary"]["building_count"] == 0:
            raise ValueError("当前范围内未在 GlobalBuildingAtlas 2025 检出建筑要素，请检查项目坐标是否为 WGS-84。")

        ctx.check_cancelled()
        ctx.begin_commit()
        out_path = save_gba_extraction(res, tag=proj_id, download_root=root)
        ctx.update(progress=95, message="正在写入项目空间引擎与 3D 渲染层…", output_path=str(out_path))
        apply_res = _apply_extracted_buildings_to_project(
            geojson_path=out_path,
            target_mode=target_mode,
            proj_id=proj_id,
            source_label="gba_2025",
            data_year=GBA_DATA_YEAR,
            snapshot_date=GBA_DATA_YEAR,
            region_name=f"GBA 2025 ({proj_id})",
            attribution=GBA_CITATION,
            buffer_m=buffer_m,
        )
        summary = res["summary"]
        valid_h = int(summary.get("valid_height_count") or 0)
        est_h = int(summary.get("estimated_height_count") or 0)
        if valid_h > 0 and summary.get("mean_height_m") is not None:
            h_msg = f"源高 {valid_h:,} 栋（均高 {summary['mean_height_m']} m，推算均值 {summary.get('mean_floor', '-')} 层）"
            if est_h > 0:
                h_msg += f"，缺值默认估计 {est_h:,} 栋"
        else:
            def_f = summary.get("default_fallback_floor", 4)
            h_msg = f"无源高，{est_h:,} 栋按默认估计 12 m / {def_f} 层"
        ctx.update(
            progress=100,
            message=f"GlobalBuildingAtlas 2025 完成：{summary['building_count']:,} 栋（{h_msg}；{summary['mb_fetched']} MB）",
            output_path=str(out_path),
        )
        return {
            "status": "ok",
            "summary": summary,
            "output_path": str(out_path),
            **apply_res,
        }

    jm = get_job_manager()
    job = jm.submit_job(name=f"提取 GlobalBuildingAtlas 2025 3D 建筑 (+{int(buffer_m)}m)", category="building_extract", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"], "query_bbox": [round(v, 6) for v in query_bbox]}


# ═══════════════════════════════════════════════════════════════════════════════
# Engine A2: Local 62-City Real-Floor Archive
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/city62/catalog")
def get_city62_catalog(
    source_dir: str | None = Query(default=None),
    download_root: str | None = Query(default=None),
) -> dict[str, Any]:
    """Scan local 62-city building archive directory, deduplicate copies, and highlight active project's city."""
    root = _resolve_root(download_root)
    active_hint = ""
    try:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        info = get_spatial_engine_v2().get_active_project() or {}
        active_hint = f"{info.get('city', '')} {info.get('name', '')}".strip()
    except Exception:
        pass
    from src.engines.city62_buildings import scan_city62_catalog

    return scan_city62_catalog(
        source_dir=source_dir,
        download_root=root,
        active_city_hint=active_hint,
    )


@router.post("/city62/convert")
def convert_city62_batch_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Batch pre-convert selected local 62-city archives (.rar/.zip/.shp) into fast GeoParquet caches."""
    cities = _dedup_cities(payload.get("cities"))
    source_dir = str(payload.get("source_dir") or "").strip() or None
    floor_height_m = _parse_float(payload.get("floor_height_m"), 3.2, min_v=2.4, max_v=5.0, field="floor_height_m")
    force = bool(payload.get("force", False))
    root = _resolve_root(payload.get("download_root"))

    def _worker(ctx: JobContext) -> dict[str, Any]:
        from src.engines.city62_buildings import convert_city62_to_parquet

        results: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        total = len(cities)
        for idx, cname in enumerate(cities, start=1):
            ctx.check_cancelled()
            base_pct = int(((idx - 1) / total) * 95)

            def _sub(pct: int, msg: str, _i: int = idx, _b: int = base_pct) -> None:
                ctx.update(progress=min(98, _b + int(pct * 0.95 / total)), message=f"[{_i}/{total}] {msg}", log=msg)

            try:
                conv = convert_city62_to_parquet(
                    cname,
                    source_dir=source_dir,
                    download_root=root,
                    floor_height_m=floor_height_m,
                    force=force,
                    progress_cb=_sub,
                    check_cancelled=ctx.check_cancelled,
                )
                results.append(conv["metadata"])
            except Exception as exc:
                if exc.__class__.__name__ == "JobCancelledError":
                    raise
                failed.append({"city": cname, "error": str(exc)})
                ctx.update(log=f"{cname} 转换失败：{exc}")

        if not results and failed:
            raise RuntimeError(f"勾选的 {len(failed)} 个城市全部转换失败（首个错误：{failed[0]['error']}）。")
        msg = f"本地 62 城缓存转换完成：成功 {len(results)} 城" + (f"，失败 {len(failed)} 城" if failed else "")
        ctx.update(progress=100, message=msg)
        return {"status": "ok", "imported": False, "converted": results, "failed": failed, "message": msg}

    jm = get_job_manager()
    job = jm.submit_job(name=f"转换缓存 {len(cities)} 城建筑模型 (.parquet)", category="building_extract", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"], "city_count": len(cities)}


@router.post("/city62/import")
def import_city62_buildings_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Lazily convert selected 62-city archives, clip to project bbox + buffer, and import or enrich 3D buildings."""
    cities = _dedup_cities(payload.get("cities"))
    target_mode = str(payload.get("target_mode") or "osm_context_enrich").strip().lower()
    if target_mode not in VALID_TARGET_MODES:
        raise HTTPException(status_code=422, detail=f"无效的导入目标 target_mode：{target_mode}")

    source_dir = str(payload.get("source_dir") or "").strip() or None
    clip_to_project = bool(payload.get("clip_to_project", True))
    buffer_m = _parse_float(payload.get("buffer_m"), 800.0, min_v=0.0, max_v=5000.0, field="buffer_m")
    floor_height_m = _parse_float(payload.get("floor_height_m"), 3.2, min_v=2.4, max_v=5.0, field="floor_height_m")
    max_buildings = _parse_int(payload.get("max_buildings"), 120000, min_v=500, max_v=150000, field="max_buildings")
    root = _resolve_root(payload.get("download_root"))
    proj_id = get_active_project_id()

    explicit_bbox = _parse_bbox_arg(payload.get("bbox"))
    clip_bbox: tuple[float, float, float, float] | None = None
    if explicit_bbox is not None:
        clip_bbox = _expand_bbox_meters(explicit_bbox, buffer_m)
    elif clip_to_project:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        base_bbox = get_spatial_engine_v2().get_project_bbox(proj_id)
        if base_bbox is None:
            raise HTTPException(
                status_code=422,
                detail="当前项目尚未导入红线或底图，无法按项目范围裁切；请先导入红线，或关闭「按当前项目红线自动裁切」再重试。",
            )
        clip_bbox = _expand_bbox_meters(base_bbox, buffer_m)

    def _worker(ctx: JobContext) -> dict[str, Any]:
        from src.engines.city62_buildings import extract_city62_for_bbox

        ctx.update(progress=2, message=f"正在按需加载并裁切本地城市建筑（{'、'.join(cities[:3])}）…")
        res = extract_city62_for_bbox(
            cities,
            bbox=clip_bbox,
            source_dir=source_dir,
            download_root=root,
            floor_height_m=floor_height_m,
            max_buildings=max_buildings,
            include_geojson=False,
            progress_cb=lambda pct, msg: ctx.update(progress=min(92, pct), message=msg, log=msg),
            check_cancelled=ctx.check_cancelled,
        )
        ctx.check_cancelled()
        ctx.begin_commit()
        out_path = res["output_path"]
        ctx.update(progress=95, message="正在导入项目空间引擎并更新 3D 建筑高度…", output_path=out_path)
        apply_res = _apply_extracted_buildings_to_project(
            geojson_path=out_path,
            target_mode=target_mode,
            proj_id=proj_id,
            source_label="city62_local",
            data_year="2018-2020",
            snapshot_date="2018-2020",
            region_name="、".join(cities[:3]),
            attribution="本地 62 城真楼层建筑白模（约 2018–2020，仅限离线教学研究）",
            buffer_m=buffer_m,
        )
        summary = res["summary"]
        valid_f = int(summary.get("valid_floor_count") or 0)
        est_h = int(summary.get("estimated_height_count") or 0)
        if valid_f > 0 and summary.get("mean_floor") is not None:
            f_msg = f"有效楼层 {valid_f:,} 栋（均值 {summary['mean_floor']} 层，推算 {summary.get('mean_height_m', '-')} m）"
            if est_h > 0:
                f_msg += f"，缺值估计 {est_h:,} 栋"
        elif summary.get("mean_height_m") is not None:
            f_msg = f"源高均值 {summary['mean_height_m']} m（缺值估计 {est_h:,} 栋）"
        else:
            f_msg = f"无有效楼层/高度，{est_h:,} 栋按默认估计"
        ctx.update(
            progress=100,
            message=f"62 城建筑提取完成：{summary['building_count']:,} 栋（{f_msg}）",
            output_path=out_path,
        )
        return {
            "status": "ok",
            "summary": summary,
            "output_path": out_path,
            **apply_res,
        }

    jm = get_job_manager()
    label = "、".join(cities[:2]) + (" 等" if len(cities) > 2 else "")
    job = jm.submit_job(name=f"导入 62 城真楼层建筑：{label}", category="building_extract", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"]}


# ═══════════════════════════════════════════════════════════════════════════════
# Engine C: Remote-Sensing / Drone Orthophoto AI + Shadow Photogrammetry + Rust
# ═══════════════════════════════════════════════════════════════════════════════

def _validate_imagery_path(raw_path: str) -> Path:
    img_path = raw_path.strip()
    if not img_path:
        raise HTTPException(status_code=400, detail="必须提供影像路径 image_path。")
    p = Path(img_path)
    if not p.is_file():
        raise HTTPException(status_code=404, detail=f"影像文件不存在：{img_path}")
    if p.suffix.lower() not in ALLOWED_IMAGERY_EXTS:
        raise HTTPException(
            status_code=422,
            detail=f"不支持的影像格式 {p.suffix or '(空)'}；支持 GeoTIFF (.tif/.tiff)、PNG、JPG、BMP、WEBP。",
        )
    return p


@router.post("/imagery/inspect")
def inspect_imagery_endpoint(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Inspect a local GeoTIFF/PNG/JPG aerial image and resolve its WGS-84 extent & GSD."""
    p = _validate_imagery_path(str(payload.get("image_path") or ""))

    fallback_bbox: tuple[float, float, float, float] | None = None
    try:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        fallback_bbox = get_spatial_engine_v2().get_project_bbox(get_active_project_id())
    except Exception:
        pass

    from src.engines.rs_imagery_extractor import get_rs_kernel_status, inspect_rs_imagery

    try:
        info = inspect_rs_imagery(p, fallback_bbox=fallback_bbox)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"无法解析影像文件：{exc}") from exc

    info["used_project_fallback_bbox"] = bool((not info["georeferenced"]) and (info["bbox"] is not None))
    info["rust_kernel"] = get_rs_kernel_status()
    return info


@router.post("/imagery/upload")
def upload_imagery_endpoint(
    file: UploadFile = File(...),
    download_root: str | None = Query(default=None),
) -> dict[str, Any]:
    """Upload a remote-sensing GeoTIFF/PNG/JPG into writable local workspace and inspect georeferencing.

    Implemented as sync `def` so FastAPI executes disk I/O + PIL inspection in its worker threadpool
    without stalling the asyncio event loop.
    """
    raw_name = Path(file.filename or "rs_image.tif").name
    ext = Path(raw_name).suffix.lower()
    if ext not in ALLOWED_IMAGERY_EXTS:
        raise HTTPException(
            status_code=422,
            detail=f"不支持的影像格式 {ext or '(空)'}；支持 GeoTIFF (.tif/.tiff)、PNG、JPG、BMP、WEBP。",
        )
    root = _resolve_root(download_root) or get_writable_gis_downloads_dir()
    safe_stem = re.sub(r"[^a-zA-Z0-9_\-\u4e00-\u9fa5]", "_", Path(raw_name).stem)[:60] or "rs_image"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    upload_dir = root / "rs_imagery_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / f"{safe_stem}_{stamp}_{uuid.uuid4().hex[:8]}{ext}"

    total_written = 0
    max_bytes = 512 * 1024 * 1024  # 512 MB cap
    try:
        with dest.open("wb") as fp:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise HTTPException(status_code=413, detail="单张影像超过 512 MB 上限，请先裁剪或使用本地路径直读。")
                fp.write(chunk)
        if total_written == 0:
            raise HTTPException(status_code=422, detail="上传的影像文件为空（0 字节）。")

        fallback_bbox: tuple[float, float, float, float] | None = None
        try:
            from src.core.spatial_engine_v2 import get_spatial_engine_v2

            fallback_bbox = get_spatial_engine_v2().get_project_bbox(get_active_project_id())
        except Exception:
            pass

        from src.engines.rs_imagery_extractor import get_rs_kernel_status, inspect_rs_imagery

        try:
            info = inspect_rs_imagery(dest, fallback_bbox=fallback_bbox)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"上传文件不是有效的遥感/图片格式或尺寸超限：{exc}") from exc
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"影像上传写入失败：{exc}") from exc

    info["used_project_fallback_bbox"] = bool((not info["georeferenced"]) and (info["bbox"] is not None))
    info["rust_kernel"] = get_rs_kernel_status()
    return {"status": "ok", "saved_path": str(dest), "size_bytes": total_written, "inspect": info}


@router.post("/imagery/extract")
def extract_imagery_buildings_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Extract vectorized building footprints + shadow-photogrammetry heights/floors from an aerial/RS image."""
    p = _validate_imagery_path(str(payload.get("image_path") or ""))

    target_mode = str(payload.get("target_mode") or "project_buildings").strip().lower()
    if target_mode not in VALID_TARGET_MODES:
        raise HTTPException(status_code=422, detail=f"无效的导入目标 target_mode：{target_mode}")

    method = str(payload.get("method") or "auto").strip().lower()
    if method not in ("auto", "segformer", "mbi"):
        raise HTTPException(status_code=422, detail=f"不支持的分割算法 method：{method}（可选 auto/segformer/mbi）。")

    explicit_bbox = _parse_bbox_arg(payload.get("bbox"))
    capture_datetime = str(payload.get("capture_datetime") or "2025-06-15T10:30:00").strip()
    sun_alt = _parse_optional_float(payload.get("sun_altitude_deg"), min_v=8.0, max_v=82.0, field="sun_altitude_deg")
    sun_az = _parse_optional_float(payload.get("sun_azimuth_deg"), min_v=0.0, max_v=360.0, field="sun_azimuth_deg")
    floor_height_m = _parse_float(payload.get("floor_height_m"), 3.2, min_v=2.4, max_v=5.0, field="floor_height_m")
    min_area_m2 = _parse_float(payload.get("min_area_m2"), 20.0, min_v=5.0, max_v=500.0, field="min_area_m2")
    fuse_gba_prior = bool(payload.get("fuse_gba_prior", True))
    use_rust = bool(payload.get("use_rust", True))
    root = _resolve_root(payload.get("download_root"))
    proj_id = get_active_project_id()

    fallback_bbox = explicit_bbox
    if fallback_bbox is None:
        try:
            from src.core.spatial_engine_v2 import get_spatial_engine_v2

            fallback_bbox = get_spatial_engine_v2().get_project_bbox(proj_id)
        except Exception:
            fallback_bbox = None

    # Fail fast with HTTP 422 if file is unreadable or lacks both GeoTIFF tags and fallback bbox
    from src.engines.rs_imagery_extractor import inspect_rs_imagery

    try:
        preflight = inspect_rs_imagery(p, fallback_bbox=fallback_bbox)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"无法读取影像文件：{exc}") from exc
    if not preflight.get("bbox"):
        raise HTTPException(
            status_code=422,
            detail="该影像未包含 GeoTIFF 地理坐标信息，请填写四至经纬度 (WGS-84) 或先为项目导入红线。",
        )

    def _worker(ctx: JobContext) -> dict[str, Any]:
        from src.engines.rs_imagery_extractor import extract_buildings_from_imagery

        ctx.update(progress=3, message=f"准备解析影像 {p.name} 并提取建筑基底与阴影层高…")
        res = extract_buildings_from_imagery(
            p,
            bbox=fallback_bbox,
            method=method,
            capture_datetime=capture_datetime,
            sun_altitude_deg=sun_alt,
            sun_azimuth_deg=sun_az,
            floor_height_m=floor_height_m,
            min_area_m2=min_area_m2,
            fuse_gba_prior=fuse_gba_prior,
            use_rust=use_rust,
            download_root=root,
            progress_cb=lambda pct, msg: ctx.update(progress=min(92, pct), message=msg, log=msg),
            check_cancelled=ctx.check_cancelled,
        )
        summary = res["summary"]
        out_path = res["output_path"]
        if summary["building_count"] == 0 and target_mode != "export_only":
            raise ValueError("该影像中未检出有效建筑轮廓，未覆盖当前项目图层（请检查影像分辨率、四至坐标或切换分割算法）。")

        ctx.check_cancelled()
        ctx.begin_commit()
        apply_res: dict[str, Any] = {"imported": False, "target_mode": target_mode}
        if summary["building_count"] > 0 and target_mode != "export_only":
            ctx.update(progress=95, message="正在将提取结果写入项目 3D 空间引擎…", output_path=out_path)
            apply_res = _apply_extracted_buildings_to_project(
                geojson_path=out_path,
                target_mode=target_mode,
                proj_id=proj_id,
                source_label=f"rs_imagery_{summary['seg_backend']}",
                data_year=str(capture_datetime)[:4] or "2026",
                snapshot_date=str(capture_datetime)[:10] or "2026",
                region_name=p.stem,
                attribution=summary.get("citation", ""),
            )
        valid_h = int(summary.get("valid_height_count") or 0)
        est_h = int(summary.get("estimated_height_count") or 0)
        if valid_h > 0 and summary.get("mean_height_m") is not None:
            rs_msg = f"反演/先验 {valid_h:,} 栋（均高 {summary['mean_height_m']} m，推算均值 {summary.get('mean_floor', '-')} 层）"
            if est_h > 0:
                rs_msg += f"，启发式估计 {est_h:,} 栋"
        else:
            rs_msg = f"无阴影/先验源高（{est_h:,} 栋为启发式估计）"
        ctx.update(
            progress=100,
            message=(
                f"遥感提取完成（{summary['seg_backend'].upper()} / {summary['acceleration']}）："
                f"{summary['building_count']} 栋（{rs_msg}）"
            ),
            output_path=out_path,
        )
        return {
            "status": "ok",
            "summary": summary,
            "output_path": out_path,
            **apply_res,
        }

    jm = get_job_manager()
    job = jm.submit_job(name=f"遥感影像提取建筑与层高：{p.name}", category="building_extract", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"]}
