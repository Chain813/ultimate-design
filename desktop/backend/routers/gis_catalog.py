"""National China GIS base-map catalog, resumable download, Shapefile audit, and 3D OSM context router."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from desktop.backend.deps import format_sse_data, verify_session_token
from desktop.backend.job_manager import JobContext, get_job_manager
from desktop.backend.teaching_elevation import download_events
from src.core.runtime_adapter import clear_all_caches, get_active_project_id
from src.engines.china_gis_catalog import (
    download_admin_boundary,
    download_province_osm,
    download_provinces_osm_batch,
    get_gis_catalog_summary,
    import_local_osm_zip,
    inspect_shapefile_dir,
    list_local_downloads,
    resolve_province_selection,
)

logger = logging.getLogger("ultimateDESIGN.backend.gis_catalog")

router = APIRouter(
    prefix="/api/v1/gis-catalog",
    tags=["gis-catalog"],
    dependencies=[Depends(verify_session_token)],
)


def _resolve_root(raw: Any) -> Path | None:
    s = str(raw or "").strip()
    return Path(s) if s else None


@router.get("/catalog")
def get_catalog(
    download_root: str | None = Query(default=None),
    refresh_remote: bool = Query(default=False),
) -> dict[str, Any]:
    """Return 34-province OSM catalog, 2021 DataV admin presets, local downloads, and project context."""
    root = _resolve_root(download_root)
    summary = get_gis_catalog_summary(download_root=root, try_remote_manifest=bool(refresh_remote))
    summary["downloads"] = list_local_downloads(download_root=root)

    try:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        engine = get_spatial_engine_v2()
        summary["project_context"] = engine.get_osm_context_status(get_active_project_id())
    except Exception as exc:
        logger.debug("Unable to read active project OSM context status: %s", exc)
        summary["project_context"] = {"mounted": False}

    return summary


@router.get("/downloads")
def get_local_downloads(download_root: str | None = Query(default=None)) -> dict[str, Any]:
    """List all registered local OSM & administrative boundary datasets with year metadata."""
    root = _resolve_root(download_root)
    items = list_local_downloads(download_root=root)
    return {"status": "ok", "count": len(items), "downloads": items}


@router.post("/download/teaching-elevation")
def download_teaching_elevation() -> StreamingResponse:
    """Stream progress on a worker thread, then one verified archive."""
    return StreamingResponse(
        (format_sse_data(event) for event in download_events()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/download/osm")
def download_osm_province_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Submit an asynchronous resumable download job for one of the 34 Chinese provinces."""
    province_id = str(payload.get("province_id") or "").strip().lower()
    if not province_id:
        raise HTTPException(status_code=400, detail="必须指定 province_id（如 jilin、guangdong、taiwan）。")
    try:
        entry = resolve_province_selection([province_id])[0]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    source = str(payload.get("source") or "auto").strip().lower()
    custom_url = str(payload.get("custom_url") or "").strip() or None
    if source == "custom" and not (custom_url and custom_url.startswith(("http://", "https://"))):
        raise HTTPException(status_code=400, detail="自定义下载源必须提供有效的 http(s) URL。")
    root = _resolve_root(payload.get("download_root"))

    def _worker(ctx: JobContext) -> dict[str, Any]:
        ctx.update(progress=2, message=f"准备下载 {entry.name_zh} 最新 OSM Shapefile…")
        res = download_province_osm(
            entry.id,
            source=source,
            custom_url=custom_url,
            download_root=root,
            progress_cb=lambda pct, msg: ctx.update(progress=pct, message=msg, log=msg),
            check_cancelled=ctx.check_cancelled,
        )
        ctx.update(progress=100, message=f"{res['metadata']['region']} OSM ({res['metadata']['snapshot_date'] or res['metadata'].get('data_year') or '日期未知'}) 已就绪", output_path=res["output_path"])
        return res

    jm = get_job_manager()
    job = jm.submit_job(name=f"下载 OSM 底图：{entry.name_zh}", category="gis_catalog", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"]}


@router.post("/download/osm-batch")
def download_osm_batch_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Submit an asynchronous resumable batch download job for multiple provinces or all 34 provinces (`scope='all'`)."""
    raw_ids = payload.get("province_ids")
    scope = str(payload.get("scope") or "").strip().lower()
    source = str(payload.get("source") or "auto").strip().lower()
    custom_url = str(payload.get("custom_url") or "").strip() or None
    skip_existing = bool(payload.get("skip_existing", True))
    root = _resolve_root(payload.get("download_root"))

    try:
        entries = resolve_province_selection(
            raw_ids if isinstance(raw_ids, list) else None,
            scope=scope or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if source == "custom" and len(entries) > 1:
        raise HTTPException(status_code=400, detail="自定义镜像 URL 仅支持单省下载；多省或全国批量下载请使用自动/Geofabrik/GitHub 源。")
    if source == "custom" and not (custom_url and custom_url.startswith(("http://", "https://"))):
        raise HTTPException(status_code=400, detail="自定义下载源必须提供有效的 http(s) URL。")

    selected_ids = [e.id for e in entries]
    is_national = len(entries) >= 34
    job_label = "批量下载全国 34 省 OSM 底图" if is_national else f"批量下载 {len(entries)} 省 OSM 底图"

    def _worker(ctx: JobContext) -> dict[str, Any]:
        ctx.update(progress=1, message=f"准备{job_label}（共 {len(entries)} 省，支持断点续传）…")
        res = download_provinces_osm_batch(
            selected_ids,
            source=source,
            custom_url=custom_url,
            skip_existing=skip_existing,
            download_root=root,
            progress_cb=lambda pct, msg: ctx.update(progress=pct, message=msg, log=msg),
            check_cancelled=ctx.check_cancelled,
        )
        ctx.update(progress=100, message=res["message"], output_path=res["output_path"])
        return res

    jm = get_job_manager()
    job = jm.submit_job(name=job_label, category="gis_catalog", fn=_worker)
    return {
        "status": "ok",
        "job": job,
        "job_id": job["job_id"],
        "selected_count": len(entries),
        "selected_ids": selected_ids,
    }


@router.post("/import-local-osm")
def import_local_osm_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Validate, unpack, and register a locally copied Geofabrik `.shp.zip`."""
    zip_path = str(payload.get("zip_path") or payload.get("file_path") or "").strip()
    if not zip_path:
        raise HTTPException(status_code=400, detail="必须提供本地 .shp.zip 路径 zip_path。")
    if not Path(zip_path).is_file():
        raise HTTPException(status_code=404, detail=f"本地压缩包不存在：{zip_path}")
    province_id = payload.get("province_id")
    root = _resolve_root(payload.get("download_root"))

    def _worker(ctx: JobContext) -> dict[str, Any]:
        res = import_local_osm_zip(
            zip_path,
            province_id=str(province_id) if province_id else None,
            download_root=root,
            progress_cb=lambda pct, msg: ctx.update(progress=pct, message=msg, log=msg),
        )
        ctx.update(progress=100, message=f"已导入本地 OSM ({res['metadata']['snapshot_date'] or res['metadata'].get('data_year') or '日期未知'})", output_path=res["output_path"])
        return res

    jm = get_job_manager()
    job = jm.submit_job(name=f"导入本地 OSM 包：{Path(zip_path).name}", category="gis_catalog", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"]}


@router.post("/download/boundary")
def download_boundary_endpoint(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Fetch 2021 DataV administrative boundary directly from upstream (WGS-84 safe conversion + GeoJSON/SHP)."""
    adcode = str(payload.get("adcode") or "100000").strip()
    include_children = bool(payload.get("include_children", True))
    crs_mode = str(payload.get("crs_mode") or "wgs84").strip().lower()
    export_format = str(payload.get("export_format") or "both").strip().lower()
    set_as_boundary = bool(payload.get("set_as_project_boundary", False))
    root = _resolve_root(payload.get("download_root"))
    proj_id = get_active_project_id()
    if set_as_boundary and payload.get("project_id", proj_id) != proj_id:
        raise HTTPException(409, "工程已切换，未导入研究范围。")

    if set_as_boundary and crs_mode != "wgs84":
        raise HTTPException(status_code=422, detail="仅 WGS-84 纠偏后的行政区划可导入为项目红线，避免与底图产生 300–700m 偏移。")

    try:
        res = download_admin_boundary(
            adcode,
            include_children=include_children,
            crs_mode=crs_mode,
            export_format=export_format,
            download_root=root,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    project_version: int | None = None
    boundary_src = res.get("geojson_path") or res.get("shp_path")
    if set_as_boundary and boundary_src:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        engine = get_spatial_engine_v2()
        if proj_id != get_active_project_id():
            raise HTTPException(409, "工程已切换，未导入研究范围。")
        res["project_id"] = proj_id
        engine.ingest_local_file("boundary", boundary_src, project_id=proj_id)
        clear_all_caches()
        project_version = engine.get_project_version(proj_id)
        res["imported_as_boundary"] = True
        res["project_version"] = project_version

    return res


@router.post("/audit-dir")
def audit_shapefile_directory(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Audit a local Shapefile directory for .shx header corruption, .prj degree/meter mismatch, and truncation."""
    raw_dir = str(payload.get("dir_path") or payload.get("path") or "").strip()
    if not raw_dir:
        raise HTTPException(status_code=400, detail="必须提供待检测目录 dir_path。")
    audit = inspect_shapefile_dir(Path(raw_dir))
    return {"status": "ok", "dir_path": raw_dir, "audit": audit}


@router.get("/context/status")
def get_context_status() -> dict[str, Any]:
    """Return active project's 3D OSM context mount metadata and year tags."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    return {"status": "ok", **engine.get_osm_context_status(get_active_project_id())}


@router.post("/context/mount")
def mount_context_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Clip and mount a downloaded provincial OSM directory as 3D surrounding context for the active project."""
    osm_dir = str(payload.get("osm_dir") or "").strip()
    if not osm_dir:
        raise HTTPException(status_code=400, detail="必须提供已解压的省级 OSM 目录 osm_dir。")
    osm_path = Path(osm_dir)
    if not osm_path.is_dir():
        raise HTTPException(status_code=404, detail=f"OSM 目录不存在：{osm_dir}")

    # Preflight integrity audit so corrupted .shx/.shp/.dbf/.prj or empty dirs fail loudly with a clear fix hint
    audit = inspect_shapefile_dir(osm_path)
    fatal_issues = [i for i in audit["issues"] if i["severity"] == "error"]
    if fatal_issues:
        first = fatal_issues[0]
        layer_prefix = f"{first['layer']}：" if first.get("layer") else ""
        raise HTTPException(
            status_code=422,
            detail=f"该目录存在损坏或缺失的 Shapefile 文件（{layer_prefix}{first['message']}），请重新下载干净数据包。",
        )

    proj_id = get_active_project_id()
    buffer_m = float(payload.get("buffer_m", 2000.0))
    dx_m = float(payload.get("dx_m", 0.0))
    dy_m = float(payload.get("dy_m", 0.0))
    mask_expand_m = float(payload.get("mask_expand_m", 0.0))
    layer_states = payload.get("layer_states") if isinstance(payload.get("layer_states"), dict) else None

    def _worker(ctx: JobContext) -> dict[str, Any]:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        ctx.update(progress=15, message=f"正在按外扩 {int(buffer_m)} m 裁切并物化 3D OSM 周边底图…")
        engine = get_spatial_engine_v2()
        meta = engine.mount_osm_context(
            osm_path,
            buffer_m=buffer_m,
            dx_m=dx_m,
            dy_m=dy_m,
            mask_expand_m=mask_expand_m,
            layer_states=layer_states,
            project_id=proj_id,
        )
        clear_all_caches()
        ctx.update(
            progress=100,
            message=f"3D 周边语境底图已挂载（{meta.get('region', '')} · {meta.get('snapshot_date') or meta.get('data_year') or '日期未知'}）",
            output_path=str(osm_path),
        )
        return {"status": "ok", "context": meta, "project_version": meta.get("project_version")}

    jm = get_job_manager()
    job = jm.submit_job(name=f"挂载 3D OSM 周边底图 ({int(buffer_m)}m)", category="gis_context", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"]}


@router.patch("/context/settings")
def update_context_settings(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Update transition-band mask expansion, OSM-only dx/dy shift, or per-layer coverage states."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    try:
        meta = engine.update_osm_context_settings(
            mask_expand_m=payload.get("mask_expand_m"),
            layer_states=payload.get("layer_states") if isinstance(payload.get("layer_states"), dict) else None,
            dx_m=payload.get("dx_m"),
            dy_m=payload.get("dy_m"),
            project_id=get_active_project_id(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    clear_all_caches()
    return {"status": "ok", "context": meta, "project_version": meta.get("project_version")}


@router.delete("/context")
def clear_context() -> dict[str, Any]:
    """Unmount OSM context layers from the active project."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    res = engine.clear_osm_context(get_active_project_id())
    clear_all_caches()
    return {"status": "ok", **res}


def _bbox_around_center(lon: float, lat: float, radius_m: float) -> tuple[float, float, float, float]:
    import math

    rad = max(300.0, min(5000.0, float(radius_m)))
    dlat = rad / 111320.0
    dlon = rad / max(1e-6, 111320.0 * math.cos(math.radians(lat)))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


@router.post("/auto-hydrate")
def auto_hydrate_region_async(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Auto-download/cache local provincial OSM SHP and 3D buildings for a newly selected region."""
    from src.engines.china_gis_catalog import PROVINCE_BY_ADCODE, PROVINCE_BY_ID

    proj_id = str(payload.get("project_id") or "").strip() or get_active_project_id()
    province_code = str(payload.get("province_code") or "").strip()
    province_id = str(payload.get("province_id") or "").strip().lower()
    city_name = str(payload.get("city_name") or "").strip()
    radius_m = float(payload.get("radius_m", 1500.0))
    buffer_m = float(payload.get("buffer_m", 1200.0))
    root = _resolve_root(payload.get("download_root"))

    entry = PROVINCE_BY_ADCODE.get(province_code) or PROVINCE_BY_ID.get(province_id)
    if entry is None and (province_id or province_code or city_name):
        for candidate in (province_id, province_code, city_name):
            if not candidate:
                continue
            try:
                entry = resolve_province_selection([candidate])[0]
                break
            except ValueError:
                continue

    explicit_bbox: tuple[float, float, float, float] | None = None
    raw_bbox = payload.get("bbox")
    if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
        try:
            b = tuple(float(v) for v in raw_bbox)
            if b[0] < b[2] and b[1] < b[3]:
                explicit_bbox = b  # type: ignore[assignment]
        except (TypeError, ValueError):
            explicit_bbox = None

    if explicit_bbox is None:
        raw_center = payload.get("center")
        if isinstance(raw_center, (list, tuple)) and len(raw_center) == 2:
            try:
                explicit_bbox = _bbox_around_center(float(raw_center[0]), float(raw_center[1]), radius_m)
            except (TypeError, ValueError):
                explicit_bbox = None

    if explicit_bbox is None:
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        explicit_bbox = get_spatial_engine_v2().get_project_bbox(proj_id)

    if explicit_bbox is None:
        raise HTTPException(status_code=422, detail="未获取到有效地区坐标范围，无法自动加载当地数据。")

    region_label = city_name or (entry.name_zh if entry else "当前地区")

    def _worker(ctx: JobContext) -> dict[str, Any]:
        from desktop.backend.routers.building_extract import _apply_extracted_buildings_to_project
        from src.core.spatial_engine_v2 import get_spatial_engine_v2

        engine = get_spatial_engine_v2()
        shp_mounted = False
        bldg_count = 0
        bldg_source = ""
        notes: list[str] = []
        latest_version: int | None = None

        # Step 1: Local cached or downloaded provincial OSM SHP
        if entry is not None:
            ctx.check_cancelled()
            ctx.update(progress=5, message=f"正在检查本地 {entry.name_zh} SHP 缓存…")
            osm_dir: Path | None = None
            for item in list_local_downloads(download_root=root):
                if item.get("kind") in ("osm_province", "osm_shp") and item.get("province_id") == entry.id:
                    cand_raw = str(item.get("extract_dir") or item.get("output_path") or "").strip()
                    if not cand_raw:
                        continue
                    cand = Path(cand_raw)
                    if cand.is_dir():
                        audit = inspect_shapefile_dir(cand)
                        if not any(i["severity"] == "error" for i in audit["issues"]):
                            osm_dir = cand
                            break

            if osm_dir is None:
                ctx.update(
                    progress=8,
                    message=f"正在下载当地数据：{entry.name_zh} OSM SHP（约 {entry.approx_mb} MB）…",
                )
                try:
                    dl = download_province_osm(
                        entry.id,
                        source="auto",
                        download_root=root,
                        progress_cb=lambda pct, msg: ctx.update(
                            progress=min(48, 8 + int(pct * 0.40)),
                            message=f"正在下载当地数据：{msg}",
                            log=msg,
                        ),
                        check_cancelled=ctx.check_cancelled,
                    )
                    osm_dir = Path(str(dl["output_path"]))
                except Exception as exc:
                    notes.append(f"SHP 下载跳过：{exc}")

            if osm_dir is not None and osm_dir.is_dir():
                ctx.check_cancelled()
                ctx.update(progress=52, message=f"正在裁切并挂载 {region_label} 当地 SHP 图层…")
                try:
                    meta = engine.mount_osm_context(
                        osm_dir,
                        buffer_m=buffer_m,
                        province_id=entry.id,
                        region_name=entry.name_zh,
                        project_id=proj_id,
                        explicit_bbox=explicit_bbox,
                    )
                    clear_all_caches()
                    shp_mounted = True
                    latest_version = meta.get("project_version")
                except Exception as exc:
                    notes.append(f"SHP 挂载跳过：{exc}")

        # Step 2: Local 62-city buildings first -> GlobalBuildingAtlas 2025 fallback
        ctx.check_cancelled()
        ctx.update(progress=60, message=f"正在加载 {region_label} 当地 3D 建筑…")
        city62_matched = False
        if city_name:
            try:
                from src.engines.city62_buildings import extract_city62_for_bbox, scan_city62_catalog

                cat = scan_city62_catalog(download_root=root)
                avail_cities = [
                    str(c.get("city") or "")
                    for c in (cat.get("cities") or [])
                    if c.get("city")
                ]
                matched = [c for c in avail_cities if c in city_name or city_name.rstrip("市区县") in c]
                if matched:
                    city62_matched = True
                    ctx.update(progress=66, message=f"正在裁切本地 62 城真楼层建筑（{matched[0]}）…")
                    res62 = extract_city62_for_bbox(
                        [matched[0]],
                        bbox=explicit_bbox,
                        download_root=root,
                        max_buildings=50000,
                        include_geojson=False,
                        progress_cb=lambda pct, msg: ctx.update(
                            progress=min(92, 66 + int(pct * 0.25)),
                            message=f"正在加载当地建筑：{msg}",
                        ),
                        check_cancelled=ctx.check_cancelled,
                    )
                    if res62["summary"]["building_count"] > 0:
                        apply_res = _apply_extracted_buildings_to_project(
                            geojson_path=res62["output_path"],
                            target_mode="osm_context_enrich",
                            proj_id=proj_id,
                            source_label="city62_local",
                            data_year="2018-2020",
                            snapshot_date="2018-2020",
                            region_name=matched[0],
                            attribution="本地 62 城真楼层建筑白模",
                            buffer_m=buffer_m,
                        )
                        bldg_count = int(res62["summary"]["building_count"])
                        bldg_source = "city62_local"
                        latest_version = apply_res.get("project_version") or latest_version
            except Exception as exc:
                notes.append(f"62 城本地建筑跳过：{exc}")

        if not city62_matched or bldg_count == 0:
            ctx.check_cancelled()
            ctx.update(progress=68, message=f"正在下载当地数据：{region_label} 3D 建筑（GlobalBuildingAtlas）…")
            try:
                from src.engines.gba_buildings import (
                    GBA_CITATION,
                    GBA_DATA_YEAR,
                    query_gba_buildings_for_bbox,
                    save_gba_extraction,
                )

                res_gba = query_gba_buildings_for_bbox(
                    explicit_bbox,
                    max_buildings=30000,
                    progress_cb=lambda pct, msg: ctx.update(
                        progress=min(94, 68 + int(pct * 0.25)),
                        message=f"正在下载当地数据：{msg}",
                    ),
                    check_cancelled=ctx.check_cancelled,
                )
                if res_gba["summary"]["building_count"] > 0:
                    out_path = save_gba_extraction(res_gba, tag=proj_id, download_root=root)
                    apply_res = _apply_extracted_buildings_to_project(
                        geojson_path=out_path,
                        target_mode="osm_context_enrich",
                        proj_id=proj_id,
                        source_label="gba_2025",
                        data_year=GBA_DATA_YEAR,
                        snapshot_date=GBA_DATA_YEAR,
                        region_name=f"GBA 2025 ({region_label})",
                        attribution=GBA_CITATION,
                        buffer_m=buffer_m,
                    )
                    bldg_count = int(res_gba["summary"]["building_count"])
                    bldg_source = "gba_2025"
                    latest_version = apply_res.get("project_version") or latest_version
            except Exception as exc:
                notes.append(f"在线 3D 建筑跳过：{exc}")

        if not shp_mounted and bldg_count == 0:
            raise RuntimeError("未能加载当地 SHP 或建筑数据（" + "；".join(notes or ["网络或本地数据不可用"]) + "）")

        done_parts: list[str] = []
        if shp_mounted:
            done_parts.append("当地 SHP 底图已挂载")
        if bldg_count > 0:
            done_parts.append(f"3D 建筑 {bldg_count:,} 栋已加载")
        summary_msg = f"{region_label} 当地数据已就绪：" + "，".join(done_parts)
        ctx.update(progress=100, message=summary_msg)
        return {
            "status": "ok",
            "project_id": proj_id,
            "shp_mounted": shp_mounted,
            "building_count": bldg_count,
            "building_source": bldg_source,
            "project_version": latest_version,
            "notes": notes,
        }

    jm = get_job_manager()
    job = jm.submit_job(name=f"自动加载 {region_label} 当地建筑与 SHP", category="region_auto_hydrate", fn=_worker)
    return {"status": "ok", "job": job, "job_id": job["job_id"]}
