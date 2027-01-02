"""Site ingestion, 16-category asset catalog, quality check, MarkItDown, and Streetview router (Stage 00-03)."""

from __future__ import annotations

from io import BytesIO
import inspect
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import quote
import zipfile

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

from desktop.backend import osm_reference
from desktop.backend.boundary_export import download_study_boundary
from desktop.backend.deps import verify_session_token
from src.config.site import geographic_center
from src.config.site_templates import UNIVERSITY_STUDIO_CITY_PRESETS
from src.config.paths import CSV_DIR, DATA_FILES, ROOT_DIR, STREETVIEW_DIR
from src.core.runtime_adapter import bind_project, clear_all_caches, get_active_project_id
from src.data import DATA_CATEGORIES, check_data_exists, get_data_size
from src.utils.safe_zip import safe_extract_zip
from src.workflow.stage_data_bus import load_stage_output, save_stage_output

DEFAULT_PROJECT_ID = "changchun_default"
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 1024 * 1024

logger = logging.getLogger("ultimateDESIGN.backend.site_assets")

router = APIRouter(
    prefix="/api/v1/assets",
    tags=["assets"],
    dependencies=[Depends(verify_session_token)],
)

router.add_api_route("/boundary/export", download_study_boundary, methods=["GET"])


def resolve_place_bbox(place_name: str | None) -> tuple[list[float] | None, dict[str, Any] | None]:
    """Resolve [min_lon, min_lat, max_lon, max_lat] from built-in 16-city presets or live Nominatim."""
    q = (place_name or "").strip()
    if not q:
        return None, None
    q_low = q.lower()
    for p in UNIVERSITY_STUDIO_CITY_PRESETS:
        if (
            q_low in p["id"].lower()
            or q_low in p["city"].lower()
            or p["city"].rstrip("市") in q
            or q in p["name"]
        ):
            return list(p["bbox"]), p

    try:
        import requests

        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"format": "json", "limit": 1, "q": q},
            headers={"User-Agent": "UltimateDESIGN-StudentStudio/7.1"},
            timeout=5,
        )
        if resp.status_code == 200:
            items = resp.json()
            if isinstance(items, list) and items:
                bb = items[0].get("boundingbox")
                if isinstance(bb, list) and len(bb) == 4:
                    # Nominatim order: [south_lat, north_lat, west_lon, east_lon]
                    s_lat, n_lat, w_lon, e_lon = float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])
                    # Cap huge whole-city bboxes to a ~2.5km study district around center for Overpass reliability
                    if abs(e_lon - w_lon) > 0.08 or abs(n_lat - s_lat) > 0.08:
                        clon, clat = (w_lon + e_lon) * 0.5, (s_lat + n_lat) * 0.5
                        return [round(clon - 0.012, 6), round(clat - 0.009, 6), round(clon + 0.012, 6), round(clat + 0.009, 6)], None
                    return [round(w_lon, 6), round(s_lat, 6), round(e_lon, 6), round(n_lat, 6)], None
    except Exception as exc:
        logger.debug("Nominatim lookup fallback for %s: %s", q, exc)
    return None, None


@router.get("/studio-presets")
def list_studio_presets() -> dict[str, Any]:
    """Return built-in 16 Chinese urban planning studio teaching site presets."""
    return {
        "status": "ok",
        "count": len(UNIVERSITY_STUDIO_CITY_PRESETS),
        "presets": UNIVERSITY_STUDIO_CITY_PRESETS,
    }

PLANNING_KEYWORD_PATTERNS: list[str] = [
    "容积率",
    "建筑密度",
    "绿地率",
    "建筑限高",
    "历史文化街区",
    "历史建筑",
    "视线通廊",
    "天际线",
    "城市更新",
    "微更新",
    "留改拆",
    "工业遗存",
    "慢行系统",
    "公共开放空间",
    "口袋公园",
    "TOD",
    "混合用地",
    "海绵城市",
    "适老化",
    "文商旅",
]


def _extract_planning_keywords(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    for kw in PLANNING_KEYWORD_PATTERNS:
        if kw.lower() in text.lower():
            found.append(kw)
    return found


def _convert_file_to_markdown(filename: str, raw: bytes) -> tuple[str, str]:
    """Quick extraction only. Do not register a material or decode binary failures as plain text."""
    from desktop.backend import materials_parser as parser

    suffix = Path(filename).suffix.lower()
    try:
        if len(raw) > parser.MAX_BYTES:
            raise parser.TooLarge
        if suffix in {".pdf", ".docx", ".pptx"}:
            parsed = parser.parse(parser.file_kind(filename, raw), raw)
            if not parsed.blocks:
                raise parser.InvalidDocument
            return "\n\n".join(block.text for block in parsed.blocks), parsed.status
        if suffix == ".doc" and raw.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            # Retain the legacy optional converter, never treat a failed .doc as text.
            from io import BytesIO

            from markitdown import MarkItDown

            result = MarkItDown(enable_plugins=False).convert_stream(BytesIO(raw), file_extension=".doc")
            return result.text_content, "parsed"
        if suffix in {".md", ".txt", ".csv", ".json", ".yaml", ".yml"}:
            return raw.decode("utf-8-sig"), "parsed"
        raise parser.InvalidDocument
    except parser.TooLarge:
        raise HTTPException(413, "文件超过本地提取限制。") from None
    except Exception:
        raise HTTPException(422, "未提取到可读文字。请检查文件格式，扫描件请先做 OCR。") from None


def _invoke_ingest_local(
    engine: Any,
    layer_type: str,
    file_path: str,
    project_id: str | None = None,
    source_crs: str | None = None,
    coord_system: str | None = None,
) -> Any:
    """Invoke engine.ingest_local_file with flexible signature adaptation."""
    fn = getattr(engine, "ingest_local_file", None)
    if fn is None:
        raise HTTPException(status_code=500, detail="空间引擎未实现 ingest_local_file 接口")

    sig = inspect.signature(fn)
    params = sig.parameters
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}
    if has_varkw or "layer_type" in params:
        kwargs["layer_type"] = layer_type
    elif "layer" in params:
        kwargs["layer"] = layer_type

    if has_varkw or "file_path" in params:
        kwargs["file_path"] = file_path
    elif "path" in params:
        kwargs["path"] = file_path

    if project_id and (has_varkw or "project_id" in params):
        kwargs["project_id"] = project_id
    if source_crs and (has_varkw or "source_crs" in params):
        kwargs["source_crs"] = source_crs
    if coord_system and (has_varkw or "coord_system" in params):
        kwargs["coord_system"] = coord_system

    if len(kwargs) >= 2:
        return fn(**kwargs)
    return fn(layer_type, file_path)


@router.post("/ingest/local")
def ingest_local_file(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Ingest a local GIS/CSV/Excel/KML/DXF file directly by path (from Electron dialog or drag-and-drop)."""
    layer_type = str(payload.get("layer_type") or payload.get("layer") or "plots").strip()
    raw_path = str(payload.get("file_path") or payload.get("path") or "").strip()
    project_id = payload.get("project_id")
    coord_system = payload.get("coord_system")

    if not raw_path:
        raise HTTPException(status_code=400, detail="必须提供本地文件路径 file_path")

    path_obj = Path(raw_path)
    if not path_obj.is_absolute():
        path_obj = (ROOT_DIR / path_obj).resolve()
    if not path_obj.exists():
        raise HTTPException(status_code=404, detail=f"本地文件不存在: {raw_path}")

    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if project_id and project_id != get_active_project_id():
        raise HTTPException(409, "活动工程已切换，请重新选择文件。")

    try:
        with tempfile.TemporaryDirectory(prefix="ud-vector-") as staging:
            ingest_path = _unpack_vector_zip(path_obj, Path(staging)) if path_obj.suffix.lower() == ".zip" else path_obj
            result = _invoke_ingest_local(
                engine,
                layer_type,
                str(ingest_path),
                project_id=get_active_project_id(),
                source_crs=payload.get("source_crs"),
                coord_system=coord_system,
            )
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    clear_all_caches()
    save_stage_output("00", f"ingested_{layer_type}", str(path_obj))

    return {
        "status": "ok",
        "layer_type": layer_type,
        "file_path": str(path_obj),
        "project_id": get_active_project_id(),
        "project_version": engine.get_project_version(get_active_project_id()) if hasattr(engine, "get_project_version") else 1,
        "result": result,
        "rag_protected": bool(DATA_FILES["rag"].exists()),
    }


SUPPORTED_INGEST_EXTENSIONS = {
    ".shp", ".geojson", ".json", ".gpkg", ".kml", ".kmz", ".dxf", ".csv", ".xlsx", ".xls",
}


def _unpack_vector_zip(archive: Path, target: Path) -> Path:
    try:
        safe_extract_zip(archive, target)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("无法读取 ZIP 文件。") from exc
    candidates = [
        p
        for p in target.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED_INGEST_EXTENSIONS
    ]
    if len(candidates) != 1:
        raise ValueError("ZIP 内应包含一个可导入图层和它的配套文件。")
    return candidates[0]


@router.post("/ingest/upload")
async def ingest_uploaded_file(
    file: UploadFile = File(...),
    layer_type: str = Form(default="plots"),
    project_id: str | None = Form(default=None),
    source_crs: str | None = Form(default=None),
    coord_system: str | None = Form(default=None),
) -> dict[str, Any]:
    """Multipart file upload fallback saving to data/projects/<active_id>/raw/ and ingesting into DuckDB."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    if project_id and project_id != get_active_project_id():
        raise HTTPException(409, "活动工程已切换，请重新选择文件。")

    active_id = get_active_project_id()
    raw_dir = Path(tempfile.mkdtemp(prefix="upload-", dir=engine._project_dir(active_id) / "raw"))

    raw_filename = (file.filename or "").replace("\\", "/")
    safe_name = Path(raw_filename).name.strip()
    if not safe_name or safe_name in {".", ".."} or "\x00" in safe_name:
        safe_name = f"{layer_type}.geojson"
    dest_path = raw_dir / safe_name

    total_bytes = 0
    try:
        with dest_path.open("wb") as out_f:
            while True:
                chunk = await file.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"上传文件超过 {max(1, MAX_UPLOAD_BYTES // (1024 * 1024))} MB 大小限制。",
                    )
                out_f.write(chunk)
    except HTTPException:
        dest_path.unlink(missing_ok=True)
        try:
            raw_dir.rmdir()
        except OSError:
            pass
        raise
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise

    target_for_ingest = dest_path
    try:
        if dest_path.suffix.lower() == ".zip":
            target_for_ingest = _unpack_vector_zip(dest_path, raw_dir / "extracted")
        result = _invoke_ingest_local(
            engine,
            layer_type,
            str(target_for_ingest),
            project_id=active_id,
            source_crs=source_crs,
            coord_system=coord_system,
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    clear_all_caches()
    save_stage_output("00", f"uploaded_{layer_type}", str(target_for_ingest))

    return {
        "status": "ok",
        "layer_type": layer_type,
        "filename": safe_name,
        "saved_path": str(target_for_ingest),
        "project_id": active_id,
        "project_version": engine.get_project_version(active_id) if hasattr(engine, "get_project_version") else 1,
        "result": result,
        "rag_protected": bool(DATA_FILES["rag"].exists()),
    }


router.add_api_route("/osm/preflight", osm_reference.preflight, methods=["POST"])
router.add_api_route("/ingest/osm", osm_reference.submit, methods=["POST"])
router.add_api_route("/osm/reference/{job_id}/{layer}", osm_reference.download, methods=["GET"])


@router.post("/ingest/restore-default")
def restore_default_project() -> dict[str, Any]:
    """Switch back to changchun_default and restore default demonstration context."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    res = engine.switch_project("changchun_default")
    clear_all_caches()

    return {
        "status": "ok",
        "active_project_id": get_active_project_id(),
        "project": res,
        "rag_protected": bool(DATA_FILES["rag"].exists()),
        "message": "已切回长春伪满皇宫默认示范工程",
    }


# These project tables are not among the 16 teaching material categories.
_EXTRA_GIS = {"roads": "城市道路", "landuse": "现状用地", "rails": "轨道交通", "water": "水系"}
_GEOMETRY = {"boundary", "key_plots", "buildings", *_EXTRA_GIS}


def _extra_layers(counts: dict[str, int]) -> list[dict[str, Any]]:
    return [{"id": key, "title": title, "record_count": counts.get(key),
             "exists": bool(counts.get(key)), "required": False} for key, title in _EXTRA_GIS.items()]


_SAMPLE_COLUMNS_BY_CATEGORY: dict[str, list[str]] = {
    "boundary": ["名称 (name)", "多边形红线 (支持 DXF / SHP.zip / KML / GeoJSON)"],
    "buildings": ["楼层 (Floor/levels)", "高度 (height_m)", "面几何 (支持 SHP.zip / KML / DXF / GeoJSON)"],
    "key_plots": ["地块名称 (name)", "地块编号 (id)", "面几何 (支持 DXF / SHP.zip / KML / GeoJSON)"],
    "poi": ["名称 (name)", "类别 (category)", "经度 (lon)", "纬度 (lat)", "地址 (address)"],
    "traffic": ["名称 (name)", "类别 (type)", "经度 (lon)", "纬度 (lat)", "流量 (volume)", "拥堵指数 (congestion)"],
    "gvi": ["点位编号 (ID)", "经度 (lon)", "纬度 (lat)", "绿视率 (GVI)", "天空开敞度 (SVF)", "围合度 (Enclosure)"],
    "nlp_text": ["评论内容 (text)", "关键词 (keyword)", "来源 (source)", "经度 (可选)", "纬度 (可选)"],
    "landuse": ["用地类型 (lu_type)", "国标代码 (gb_code)", "面几何"],
}


def _planner_friendly_tutorial(cat: dict[str, Any]) -> dict[str, Any]:
    raw = cat.get("tutorial")
    if not isinstance(raw, dict):
        return {
            "summary": str(cat.get("description") or ""),
            "methods": [],
            "sample_fields": str(cat.get("format_desc") or ""),
            "tip": "支持直接拖拽常见规划格式文件，无需手动编写 JSON。",
        }
    methods_out: list[dict[str, Any]] = []
    for m in raw.get("methods") or []:
        if not isinstance(m, dict):
            continue
        methods_out.append({
            "name": str(m.get("name") or ""),
            "steps": [str(s) for s in (m.get("steps") or [])],
            "tip": str(m.get("tip") or ""),
        })
    return {
        "summary": str(raw.get("summary") or cat.get("description") or ""),
        "methods": methods_out,
        "sample_fields": str(raw.get("sample_fields") or cat.get("format_desc") or ""),
        "reference": str(raw.get("reference") or ""),
        "tip": str((methods_out[0]["tip"] if methods_out else "") or "支持 CGCS2000/WGS-84 坐标系自动转换。"),
    }


@router.get("/catalog")
def get_asset_catalog() -> dict[str, Any]:
    """Return the 16-category urban planning data asset tree, file existence, sizes, tutorials, and readiness."""
    project_id = get_active_project_id()
    demo = project_id == DEFAULT_PROJECT_ID
    with bind_project(project_id):
        project_counts = _project_asset_counts(project_id)
    categories_out: list[dict[str, Any]] = []

    for cat in DATA_CATEGORIES:
        cid = cat["id"]
        target = Path(cat["target_path"])
        count = project_counts.get(cid)
        exists = bool(count) if count is not None else demo and check_data_exists(cid)
        size_str = get_data_size(cid) if demo and count is None else ""
        try:
            rel_path = str(target.relative_to(ROOT_DIR)).replace("\\", "/")
        except Exception:
            rel_path = str(target).replace("\\", "/")

        accept_exts = list(cat.get("accept", []))
        if cid in {"boundary", "buildings", "key_plots", "landuse"}:
            for ext in (".shp", ".zip", ".kml", ".kmz", ".dxf", ".geojson"):
                if ext not in accept_exts:
                    accept_exts.append(ext)
        elif cid in {"poi", "traffic", "gvi", "nlp_text"}:
            for ext in (".xlsx", ".xls", ".csv"):
                if ext not in accept_exts:
                    accept_exts.append(ext)

        categories_out.append({
            "id": cid,
            "title": cat.get("title") or cat.get("name", ""),
            "icon": cat.get("icon", "📄"),
            "description": "本工程重点地块边界" if cid == "key_plots" else cat.get("description", ""),
            "target_path": rel_path if demo else "",
            "accept": accept_exts,
            "format_desc": cat.get("format_desc", ""),
            "required": bool(cat.get("required", False)),
            "exists": bool(exists),
            "size": size_str,
            "record_count": count,
            "status_label": "已挂载" if exists else ("必备缺失" if cat.get("required") else "可选未传"),
            "tutorial": _planner_friendly_tutorial(cat),
            "sample_columns": list(_SAMPLE_COLUMNS_BY_CATEGORY.get(cid, [])),
        })

    if project_id != get_active_project_id():
        raise HTTPException(409, "工程已切换，请刷新资料清单。")
    required = [item for item in categories_out if item["required"]]
    readiness = {
        "total": len(categories_out),
        "loaded": sum(item["exists"] for item in categories_out),
        "required_count": len(required),
        "required_loaded": sum(item["exists"] for item in required),
        "is_ready": all(item["exists"] for item in required),
    }
    total = max(1, int(readiness.get("total", len(categories_out))))
    loaded = int(readiness.get("loaded", 0))
    req_total = max(1, int(readiness.get("required_count", 1)))
    req_loaded = int(readiness.get("required_loaded", 0))

    return {
        "status": "ok",
        "active_project_id": project_id,
        "readiness": {
            **readiness,
            "readiness_pct": round(loaded / total * 100.0, 1),
            "required_pct": round(req_loaded / req_total * 100.0, 1),
        },
        "categories": categories_out,
        "additional_layers": _extra_layers(project_counts),
    }


def _project_asset_counts(project_id: str) -> dict[str, int]:
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    engine = get_spatial_engine_v2()
    counts = dict(engine.ensure_project_initialized(project_id)["tables"])
    counts["key_plots"] = counts.get("plots", 0)
    counts["nlp_text"] = counts.get("nlp", 0)
    if project_id != DEFAULT_PROJECT_ID:
        # A bundled shared knowledge file is not a local project upload.
        from src.engines.rag_engine import load_custom_rag_knowledge

        counts["rag_knowledge"] = len(load_custom_rag_knowledge())
    root = _resolve_streetview_root()
    counts["streetview"] = sum(p.is_dir() for p in root.glob("Point_*"))
    return counts


def run_assets_quality_check(*, include_layers: bool = False) -> list[dict[str, Any]]:
    """Run global WGS-84 spatial & CSV quality validation across all 16 DATA_CATEGORIES."""
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    results: list[dict[str, Any]] = []
    project_id = get_active_project_id()
    counts = _project_asset_counts(project_id)
    engine = get_spatial_engine_v2()
    provenance = engine.load_stage_bus_flat(project_id)
    categories = list(DATA_CATEGORIES)
    if include_layers:
        categories.extend(_extra_layers(counts))
    for cat in categories:
        cid = cat["id"]
        title = f"{cat.get('icon', '📄')} {cat.get('title') or cat.get('name', '')}"
        status = "未上传"
        issues: list[str] = []
        record_count = counts.get(cid)
        valid_ratio = None
        checked = False
        if cid in _GEOMETRY or (cid in counts and (project_id != DEFAULT_PROJECT_ID or not check_data_exists(cid))):
            if record_count:
                status = "已上传"
                if cid in _GEOMETRY:
                    layer = "plots" if cid == "key_plots" else cid
                    invalid = engine.count_invalid_geometries(layer, project_id)
                    if not 0 <= invalid <= record_count:
                        raise HTTPException(409, "图层正在变更，请重新质检。")
                    valid_ratio = (record_count - invalid) / record_count
                    checked = True
                    if invalid:
                        issues.append(f"{invalid} 条几何无效或超出 WGS84 坐标范围")
        elif project_id == DEFAULT_PROJECT_ID and check_data_exists(cid):
            target = _resolve_streetview_root() if cid == "streetview" else Path(cat["target_path"])
            status = "已上传"
            suffix = target.suffix.lower()
            if suffix == ".csv":
                try:
                    import pandas as pd

                    df = pd.read_csv(target, encoding="utf-8-sig")
                    record_count = len(df)
                    field_map = {
                        "poi": ["Name", "Lat", "Lng"],
                        "traffic": ["Name", "Type", "Lat", "Lng"],
                        "gvi": ["ID", "GVI", "SVF", "Enclosure", "Clutter"],
                    }
                    if cid in field_map:
                        missing = [c for c in field_map[cid] if c not in df.columns]
                        if missing:
                            issues.append(f"缺少字段: {', '.join(missing)}")

                    if "Lat" in df.columns and "Lng" in df.columns:
                        lats = pd.to_numeric(df["Lat"], errors="coerce")
                        lngs = pd.to_numeric(df["Lng"], errors="coerce")
                        out_lat = int((lats.isna() | (lats < -90.0) | (lats > 90.0)).sum())
                        out_lng = int((lngs.isna() | (lngs < -180.0) | (lngs > 180.0)).sum())
                        if out_lat > 0:
                            issues.append(f"{out_lat} 条记录纬度超出 WGS-84 合法范围 [-90, 90]")
                        if out_lng > 0:
                            issues.append(f"{out_lng} 条记录经度超出 WGS-84 合法范围 [-180, 180]")
                except Exception as exc:
                    issues.append(f"CSV 解析错误: {str(exc)[:60]}")

            elif suffix in (".json", ".geojson"):
                try:
                    # For large GeoJSON files (>15MB), avoid full DOM parse if possible or stream count
                    if target.stat().st_size > 15 * 1024 * 1024:
                        with target.open("r", encoding="utf-8", errors="ignore") as f:
                            head_chunk = f.read(4096)
                        if '"FeatureCollection"' not in head_chunk:
                            issues.append("GeoJSON 头部未检测到 FeatureCollection")
                        # A header check alone cannot establish a feature count.
                        record_count = None
                    else:
                        data = json.loads(target.read_text(encoding="utf-8"))
                        if isinstance(data, dict) and "features" in data:
                            record_count = len(data["features"])
                            if data.get("type") != "FeatureCollection":
                                issues.append("GeoJSON 类型不是 FeatureCollection")
                        elif isinstance(data, dict):
                            record_count = len(data)
                except Exception as exc:
                    issues.append(f"JSON 解析错误: {str(exc)[:60]}")

            elif target.is_dir():
                point_dirs = [d for d in target.iterdir() if d.is_dir()]
                record_count = len(point_dirs)
                for pd_dir in point_dirs[:5]:
                    jpg_count = len(list(pd_dir.glob("*.jpg")))
                    if jpg_count < 4:
                        issues.append(f"{pd_dir.name} 仅有 {jpg_count} 张照片 (应为 4 张)")

        if status == "未上传":
            check_status, quality_score, detail_str = "missing", "待上传", "尚未挂载"
        elif issues:
            check_status, quality_score, detail_str = "error", "有问题", "; ".join(issues)
        elif checked:
            check_status, quality_score, detail_str = "pass", "A", "几何有效，坐标在 WGS84 范围内"
        else:
            check_status, quality_score, detail_str = "unchecked", "未评定", "已挂载，未进行完整几何校验"
        layer_id = "plots" if cid == "key_plots" else cid
        meta = provenance.get(f"00_layer_source_{layer_id}")
        kind, label = "unknown", "来源未核实"
        if isinstance(meta, dict) and record_count and meta.get("count") == record_count:
            if meta.get("confirmed_by_user") and meta.get("confirmed_from") == "preset_seed":
                kind, label = "confirmed_preset", "已确认教学预设"
            elif meta.get("origin") == "preset_seed":
                kind, label = "preset_seed", "教学预设"
            elif meta.get("origin") == "explicit_import" or meta.get("file"):
                kind, label = "imported", "有导入记录"
        results.append({
            "source_kind": kind,
            "source_label": label,
            "quality_scope": "geometry" if cid in _GEOMETRY else "file",
            "id": cid,
            "title": cat.get("title") or cat.get("name", ""),
            "required": bool(cat.get("required", False)),
            "status": status,
            "record_count": record_count,
            "issue_count": len(issues),
            "grade": quality_score,
            "check_status": check_status,
            "valid_geom_ratio": valid_ratio,
            "issues": issues,
            "details": detail_str,
            # Backward-compatible Chinese table columns
            "类别": title,
            "状态": status,
            "记录数": record_count,
            "问题数": len(issues),
            "质量评级": quality_score,
            "详情": detail_str,
        })

    return results


@router.post("/quality-check")
@router.get("/quality-check")
def check_assets_quality(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep the legacy 16 rows separate from supplemental GIS layers."""
    project_id = get_active_project_id()
    if payload and payload.get("project_id") not in (None, project_id):
        raise HTTPException(409, "工程已切换，请重新质检。")
    with bind_project(project_id):
        rows = run_assets_quality_check(include_layers=True)
    if project_id != get_active_project_id():
        raise HTTPException(409, "工程已切换，请重新质检。")
    items = [r for r in rows if r["id"] not in _EXTRA_GIS]
    extra = [r for r in rows if r["id"] in _EXTRA_GIS]
    uploaded_count = sum(1 for r in items if r["status"] == "已上传")
    issue_count = sum(1 for r in rows if r["issue_count"] > 0)
    incomplete = any(r["required"] and r["check_status"] == "missing" for r in rows)
    unchecked = any(r["check_status"] == "unchecked" for r in rows)
    passed = any(r["check_status"] == "pass" for r in rows)
    overall = "FAIL" if issue_count else "INCOMPLETE" if incomplete else "UNKNOWN" if unchecked or not passed else "PASS"
    readiness_pct = round(uploaded_count / max(1, len(items)) * 100.0, 1)

    summary = {
        "project_id": project_id, "overall_status": overall,
        "total": len(items), "uploaded": uploaded_count, "issues": issue_count,
        "readiness_pct": readiness_pct, "details": items, "additional_layers": extra,
    }
    with bind_project(project_id):
        save_stage_output("00", "data_quality_check", summary)
    return {"status": "ok", "items": items, **summary}


@router.post("/markitdown")
async def extract_document_markitdown(request: Request) -> dict[str, Any]:
    """Extract only a specific project's selected source; fail closed on a foreground switch."""
    from desktop.backend import materials_parser as parser
    from desktop.backend.project_layer_settings import LayerConflict, _active_dir, _checked_file
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    multipart = "multipart/form-data" in request.headers.get("content-type", "").lower()
    if multipart:
        fields = await request.form()
    else:
        try:
            fields = await request.json()
        except ValueError:
            raise HTTPException(422, "请提交有效文本或文件。") from None
        if not isinstance(fields, dict):
            raise HTTPException(422, "请提交有效文本或文件。")
    pid = fields.get("project_id")
    if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", pid):
        raise HTTPException(422, "请明确选择工程。")
    if pid != get_active_project_id():
        raise HTTPException(409, "工程已切换，请重新选择资料。")
    engine = get_spatial_engine_v2()

    def current_folder() -> Path:
        try:
            folder = _active_dir(engine, pid)
            if not folder.is_dir():
                raise LayerConflict
            return folder
        except (LayerConflict, ValueError, OSError, KeyError, TypeError):
            raise HTTPException(409, "当前工程不可用或已切换，请重新选择资料。") from None

    with engine._lock:
        owner = current_folder()
        lock = engine._get_project_lock(pid)

    upload = fields.get("file") if multipart else None
    inline = fields.get("text") if not multipart else None
    raw_path = fields.get("file_path") or fields.get("path")
    if sum(value is not None for value in (inline, upload, raw_path)) != 1:
        raise HTTPException(422, "请仅选择一个文本来源。")

    if inline is not None:
        filename = Path(str(fields.get("filename") or "inline_taskbook.md")).name
        md_text, parse_status = inline, "parsed"
    else:
        if upload is not None and hasattr(upload, "read"):
            filename = Path(upload.filename or "document.txt").name
            raw = await upload.read(parser.MAX_BYTES + 1)
        else:
            if not isinstance(raw_path, str) or not raw_path.strip() or raw_path.startswith(("\\\\", "//")):
                raise HTTPException(422, "请选择本地规划文档。")
            source = Path(raw_path)
            filename = source.name
            if not source.is_absolute() or source.suffix.lower() not in {
                ".pdf", ".docx", ".pptx", ".doc", ".md", ".txt", ".csv", ".json", ".yaml", ".yml"
            }:
                raise HTTPException(422, "请选择支持的本地规划文档。")
            try:
                if not source.is_file() or source.is_symlink():
                    raise OSError
                with source.open("rb") as f:
                    raw = f.read(parser.MAX_BYTES + 1)
            except (OSError, ValueError):
                raise HTTPException(422, "无法读取文件，请重新选择。") from None
        md_text, parse_status = _convert_file_to_markdown(filename, raw)

    if not isinstance(md_text, str) or not md_text.strip() or re.search(r"[\x00-\x08\x0b\x0e-\x1f\ufffd]", md_text):
        raise HTTPException(422, "没有可读文字，请检查文档或输入非空文本。")
    if len(md_text) > parser.MAX_CHARS + 2 * parser.MAX_PARAGRAPHS:
        raise HTTPException(413, "文本过长，请分段提取。")
    keywords = _extract_planning_keywords(md_text)
    flag = fields.get("ingest_to_rag")
    explicit_ingest = str(flag).lower() in {"true", "1", "yes"} if multipart else flag is True
    added_chunks = 0
    with lock, engine._lock:
        if current_folder() != owner:
            raise HTTPException(409, "工程已切换，请重新选择资料。")
        with bind_project(pid):
            existing = load_stage_output("02", "extraction_res", [])
            entries = list(existing) if isinstance(existing, list) else []
            if inline is None:
                entries = [e for e in entries if not isinstance(e, dict) or e.get("file") != filename]
            entries.append({"file": filename, "text": md_text, "keywords": keywords})
            if current_folder() != owner:
                raise HTTPException(409, "工程已切换，请重新选择资料。")
            if explicit_ingest:
                from src.engines.rag_engine import _custom_rag_path, add_custom_document

                try:
                    if _checked_file(owner / "custom_rag_knowledge.json") != _custom_rag_path().absolute():
                        raise ValueError
                except (ValueError, OSError):
                    raise HTTPException(409, "无法确认本工程的知识库位置。") from None
                added_chunks = add_custom_document(filename, md_text)
            save_stage_output("02", "extraction_res", entries)
            save_stage_output("02", "extracted_docs", len(entries))
    return {
        "status": "ok",
        "project_id": pid,
        "parse_status": parse_status,
        "filename": filename,
        "markdown": md_text,
        "text": md_text,
        "keywords": keywords,
        "char_count": len(md_text),
        "rag_chunks_added": added_chunks,
    }


def _resolve_streetview_root() -> Path:
    """Resolve active streetview directory: user-configured folder -> writable user dir -> repo data/streetview."""
    from src.config.paths import get_writable_streetview_dir
    from src.config.user_settings import load_user_settings
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    project_id = get_active_project_id()
    if project_id != DEFAULT_PROJECT_ID:
        engine = get_spatial_engine_v2()
        project_dir = engine._project_dir(project_id)
        mounted = engine.load_stage_bus_flat(project_id).get("03_streetview_folder")
        if mounted and Path(mounted).is_dir():
            return Path(mounted)
        return project_dir / "streetview"

    settings = load_user_settings()
    custom_dir = str(settings.get("STREETVIEW_DIR") or "").strip()
    if custom_dir:
        p = Path(custom_dir)
        if p.exists() and p.is_dir():
            return p.resolve()

    writable_sv = get_writable_streetview_dir().resolve()
    if writable_sv.exists() and any(d.is_dir() and d.name.startswith("Point_") for d in writable_sv.iterdir()):
        return writable_sv

    repo_sv = STREETVIEW_DIR.resolve()
    if repo_sv.exists() and any(d.is_dir() and d.name.startswith("Point_") for d in repo_sv.iterdir()):
        return repo_sv

    return writable_sv


@router.get("/streetview/points")
def list_streetview_points() -> dict[str, Any]:
    """Scan active streetview directory + GVI_Results_Analysis.csv + coordinate table for 4-direction streetview inspection."""
    from src.config.user_settings import load_user_settings

    sv_root = _resolve_streetview_root()
    settings = load_user_settings()
    has_baidu_ak = bool((os.environ.get("BAIDU_MAP_AK") or settings.get("BAIDU_MAP_AK") or "").strip())
    demo = get_active_project_id() == DEFAULT_PROJECT_ID and sv_root == STREETVIEW_DIR.resolve()

    # Load coordinates from Changchun_Precise_Points.csv or .xlsx
    coords_by_id: dict[int, tuple[float, float]] = {}
    csv_coords_path = CSV_DIR / "Changchun_Precise_Points.csv"
    xlsx_coords_path = DATA_FILES.get("points")
    try:
        if demo and csv_coords_path.exists():
            import pandas as pd

            df_c = pd.read_csv(csv_coords_path, encoding="utf-8-sig")
            for _, row in df_c.iterrows():
                pid = int(row["ID"])
                coords_by_id[pid] = (float(row["Lat"]), float(row["Lng"]))
        elif demo and xlsx_coords_path and Path(xlsx_coords_path).exists():
            import pandas as pd

            df_c = pd.read_excel(xlsx_coords_path)
            for _, row in df_c.iterrows():
                pid = int(row["ID"])
                coords_by_id[pid] = (float(row["Lat"]), float(row["Lng"]))
    except Exception as exc:
        logger.warning("Failed to load streetview coordinate table: %s", exc)

    # Load GVI/SVF/BVI metrics from GVI_Results_Analysis.csv
    metrics_by_id: dict[int, dict[str, float]] = {}
    gvi_path = DATA_FILES.get("gvi", CSV_DIR / "GVI_Results_Analysis.csv")
    if demo and gvi_path and Path(gvi_path).exists():
        try:
            import pandas as pd

            df_g = pd.read_csv(gvi_path, encoding="utf-8-sig")
            if "Folder" in df_g.columns and "ID" not in df_g.columns:
                df_g["ID"] = df_g["Folder"].astype(str).str.replace("Point_", "").astype(int)
            for _, row in df_g.iterrows():
                try:
                    pid = int(row["ID"])
                except Exception:
                    continue
                metrics_by_id[pid] = {
                    "gvi": round(float(row.get("GVI", 0.0) or 0.0), 2),
                    "svf": round(float(row.get("SVF", 0.0) or 0.0), 2),
                    "bvi": round(float(row.get("building", row.get("Enclosure", 0.0)) or 0.0), 2),
                    "enclosure": round(float(row.get("Enclosure", 0.0) or 0.0), 2),
                    "clutter": round(float(row.get("Clutter", 0.0) or 0.0), 2),
                }
        except Exception as exc:
            logger.warning("Failed to parse GVI_Results_Analysis.csv: %s", exc)

    points_list: list[dict[str, Any]] = []
    if sv_root.exists():
        folders = sorted(
            [d for d in sv_root.iterdir() if d.is_dir() and d.name.startswith("Point_")],
            key=lambda d: int(re.sub(r"\D", "", d.name) or "0"),
        )
        for d in folders:
            num_str = re.sub(r"\D", "", d.name)
            if not num_str:
                continue
            pid = int(num_str)
            lat, lng = coords_by_id.get(pid, (None, None))
            metadata_path = d / "coordinates.json"
            if metadata_path.is_file():
                try:
                    coordinates = json.loads(metadata_path.read_text(encoding="utf-8"))
                    lat, lng = float(coordinates["lat"]), float(coordinates["lon"])
                except (ValueError, KeyError, TypeError, OSError):
                    logger.warning("街景点坐标无法读取：%s", d.name)
            m = metrics_by_id.get(
                pid,
                dict.fromkeys(("gvi", "svf", "bvi", "enclosure", "clutter")),
            )
            img_files = sorted([f.name for f in d.iterdir() if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png")])
            dir_map = {
                "0": "heading_0.jpg" if "heading_0.jpg" in img_files else (img_files[0] if img_files else ""),
                "90": "heading_90.jpg" if "heading_90.jpg" in img_files else (img_files[1] if len(img_files) > 1 else ""),
                "180": "heading_180.jpg" if "heading_180.jpg" in img_files else (img_files[2] if len(img_files) > 2 else ""),
                "270": "heading_270.jpg" if "heading_270.jpg" in img_files else (img_files[3] if len(img_files) > 3 else ""),
            }
            dir_map["N"] = dir_map["0"]
            dir_map["E"] = dir_map["90"]
            dir_map["S"] = dir_map["180"]
            dir_map["W"] = dir_map["270"]

            urls = {
                k: f"/api/v1/assets/streetview/image/{d.name}/{v}" if v else ""
                for k, v in dir_map.items()
            }
            points_list.append({
                "id": pid,
                "point_id": d.name,
                "folder": d.name,
                "name": d.name,
                "lat": round(lat, 6) if lat is not None else None,
                "lon": round(lng, 6) if lng is not None else None,
                "lng": round(lng, 6) if lng is not None else None,
                "gvi": m["gvi"],
                "svf": m["svf"],
                "bvi": m["bvi"],
                "enclosure": m["enclosure"],
                "clutter": m["clutter"],
                "images": img_files,
                "directions": dir_map,
                "image_urls": urls,
            })

    save_stage_output("03", "survey_points", len(points_list))
    return {
        "status": "ok",
        "count": len(points_list),
        "points": points_list,
        "streetview_dir": str(sv_root),
        "has_baidu_ak": has_baidu_ak,
        "baidu_portal_url": "https://lbsyun.baidu.com/apiconsole/key#/home",
    }


@router.post("/streetview/set-folder")
def set_streetview_folder(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Mount a user-selected local streetview folder (containing Point_* subdirectories)."""
    from src.config.user_settings import load_user_settings, save_user_settings
    from src.core.spatial_engine_v2 import get_spatial_engine_v2

    folder = str(payload.get("folder_path") or payload.get("path") or "").strip()
    if not folder:
        raise HTTPException(status_code=400, detail="请提供有效的本地街景文件夹路径")
    p = Path(folder)
    if not p.exists() or not p.is_dir():
        raise HTTPException(status_code=404, detail=f"目录不存在: {folder}")

    project_id = get_active_project_id()
    if project_id == DEFAULT_PROJECT_ID:
        settings = load_user_settings()
        settings["STREETVIEW_DIR"] = str(p.resolve())
        save_user_settings(settings)
    else:
        get_spatial_engine_v2().save_stage_bus_item("03", "streetview_folder", str(p.resolve()), project_id)
    return {
        "status": "ok",
        "streetview_dir": str(p.resolve()),
        "message": f"已挂载本地街景目录: {p.resolve()}",
    }


@router.post("/streetview/fetch")
def fetch_baidu_streetview(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Fetch 4-direction (0/90/180/270 deg) streetview images via user's own Baidu Map AK (BYOK)."""
    import requests
    from src.config.paths import get_writable_streetview_dir
    from src.config.user_settings import load_user_settings, save_user_settings

    settings = load_user_settings()
    ak = str(payload.get("ak") or payload.get("baidu_ak") or "").strip()
    if ak and "****" not in ak:
        settings["BAIDU_MAP_AK"] = ak
        save_user_settings(settings)
        os.environ["BAIDU_MAP_AK"] = ak
    else:
        ak = str(os.environ.get("BAIDU_MAP_AK") or settings.get("BAIDU_MAP_AK") or "").strip()

    if not ak:
        raise HTTPException(
            status_code=400,
            detail="尚未配置百度地图开放平台街景 AK。请前往 https://lbsyun.baidu.com/apiconsole/key#/home 申请免费服务端 AK 后填入此处。",
        )

    point = geographic_center([payload.get("lon", payload.get("lng")), payload.get("lat")])
    if not point:
        raise HTTPException(422, "请在当前工程中选择有效的街景采样点。")
    lon, lat = point

    sv_root = (
        get_writable_streetview_dir().resolve()
        if get_active_project_id() == DEFAULT_PROJECT_ID else _resolve_streetview_root()
    )
    existing_nums = [
        int(re.sub(r"\D", "", d.name) or "0")
        for d in sv_root.iterdir()
        if d.is_dir() and d.name.startswith("Point_")
    ] if sv_root.exists() else []
    next_id = max(existing_nums, default=0) + 1
    raw_pid = str(payload.get("point_id") or "").strip()
    folder_name = raw_pid if raw_pid.startswith("Point_") else (f"Point_{raw_pid}" if raw_pid.isdigit() else f"Point_{next_id}")
    target_dir = sv_root / folder_name
    target_dir.mkdir(parents=True, exist_ok=True)

    headings = payload.get("headings") or [0, 90, 180, 270]
    saved_files: list[str] = []
    errors: list[str] = []

    for h in headings:
        h_int = int(h) % 360
        url = (
            "https://api.map.baidu.com/panorama/v2"
            f"?ak={ak}&width=800&height=450&location={lon:.6f},{lat:.6f}"
            f"&fov=90&heading={h_int}&coordtype=wgs84ll"
        )
        try:
            resp = requests.get(url, timeout=12)
            ctype = resp.headers.get("content-type", "").lower()
            if resp.status_code == 200 and ctype.startswith("image/") and len(resp.content) > 2048:
                out_file = target_dir / f"heading_{h_int}.jpg"
                out_file.write_bytes(resp.content)
                saved_files.append(out_file.name)
            else:
                snippet = resp.text[:160] if not ctype.startswith("image/") else f"HTTP {resp.status_code}"
                errors.append(f"{h_int}°: {snippet}")
        except Exception as exc:
            errors.append(f"{h_int}°: {exc}")

    if not saved_files:
        raise HTTPException(
            status_code=502,
            detail=f"百度街景抓取失败（请核对 AK 权限及坐标周边是否有街景覆盖）：{'; '.join(errors[:2])}",
        )

    (target_dir / "coordinates.json").write_text(json.dumps({"lat": lat, "lon": lon}), encoding="utf-8")
    return {
        "status": "ok",
        "folder": folder_name,
        "lon": lon,
        "lat": lat,
        "saved_files": saved_files,
        "warnings": errors,
        "streetview_dir": str(sv_root),
    }


@router.get("/streetview/image/{point_folder}/{filename}")
def get_streetview_image(point_folder: str, filename: str) -> FileResponse:
    """Serve a streetview sample image with strict path traversal protection."""
    if ".." in point_folder or ".." in filename or "/" in point_folder or "\\" in point_folder:
        raise HTTPException(status_code=400, detail="非法路径访问")

    sv_root = _resolve_streetview_root()
    folder_name = point_folder if point_folder.startswith("Point_") else f"Point_{point_folder}"
    folder_path = (sv_root / folder_name).resolve()
    if not folder_path.exists() and (sv_root / point_folder).resolve().exists():
        folder_path = (sv_root / point_folder).resolve()

    try:
        if not folder_path.is_relative_to(sv_root):
            raise HTTPException(status_code=400, detail="禁止访问 streetview 目录之外的路径")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="禁止越界路径访问") from exc

    alias_map = {
        "0": "heading_0.jpg",
        "90": "heading_90.jpg",
        "180": "heading_180.jpg",
        "270": "heading_270.jpg",
        "N": "heading_0.jpg",
        "E": "heading_90.jpg",
        "S": "heading_180.jpg",
        "W": "heading_270.jpg",
        "n": "heading_0.jpg",
        "e": "heading_90.jpg",
        "s": "heading_180.jpg",
        "w": "heading_270.jpg",
    }
    resolved_name = alias_map.get(filename, filename)
    img_path = (folder_path / resolved_name).resolve()

    try:
        if not img_path.is_relative_to(sv_root):
            raise HTTPException(status_code=400, detail="禁止访问 streetview 目录之外的文件")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="禁止越界文件访问") from exc

    if not img_path.exists() or not img_path.is_file():
        raise HTTPException(status_code=404, detail=f"街景图像不存在: {point_folder}/{filename}")

    media_type = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(str(img_path), media_type=media_type)


# ═══════════════════════════════════════════════════════════════════════════
# Planner-Native Zero-JSON Endpoints: Excel Templates, Smart Analyze, Geometry Convert
# ═══════════════════════════════════════════════════════════════════════════

_MAX_MEMORY_ANALYZE_BYTES = 20 * 1024 * 1024
_MAX_CONVERT_FEATURES = 5000

_EXCEL_TEMPLATE_SPECS: dict[str, dict[str, Any]] = {
    "poi": {
        "filename": "POI兴趣点标准模板.xlsx",
        "ascii_name": "poi_template.xlsx",
        "sheet_title": "POI兴趣点填报",
        "headers": ["名称", "类别", "经度", "纬度", "地址", "备注"],
        "rows": [
            ["【示例】中心社区卫生服务站", "医疗保健", 125.3385, 43.8972, "光复北路128号", "教学示例行，填报时请替换为真实点位"],
            ["【示例】春城书店文创馆", "科教文化", 125.3401, 43.8984, "陕西路56号", "坐标默认 WGS-84；若来自高德可在导入时勾选 GCJ-02"],
            ["【示例】街角便民菜市场", "商业服务", 125.3368, 43.8959, "北京大街210号", "类别支持自由填写中文（餐饮/商业/教育/医疗/公园等）"],
            ["【示例】地铁4号线伪满皇宫站A口", "交通设施", 125.3422, 43.9005, "东三条街口", "用于活力与可达性综合评价"],
        ],
        "instructions": [
            ("填写说明", "本表用于导入城市兴趣点（POI）。系统自动识别中文表头（名称/类别/经度/纬度/地址），无需转为英文或 JSON。"),
            ("坐标系提示", "推荐使用 WGS-84 经纬度（如 GPS / QGIS / 奥维 WGS-84 导出）。若点位来自高德地图（GCJ-02）或百度地图（BD-09），导入时选择对应坐标系即可自动纠偏。"),
            ("获取途径", "可在奥维互动地图标绘导出，或从高德/百度开放平台与地方统计名录整理后直接粘贴进本表。"),
        ],
    },
    "population_facilities": {
        "filename": "人口与公服设施容量模板.xlsx",
        "ascii_name": "population_facilities_template.xlsx",
        "sheet_title": "公服与人口底数",
        "headers": ["对象类型", "片区或设施编号", "名称", "设施类别", "经度", "纬度", "总人口或容量值", "容量单位", "0-6岁人口", "65岁以上人口"],
        "rows": [
            ["需求片区", "Z1", "【示例】东站居住组团", "residential", 125.3375, 43.8965, 2400, "人", 160, 420],
            ["需求片区", "Z2", "【示例】光复路历史街区", "residential", 125.3412, 43.8988, 1850, "人", 110, 460],
            ["公服设施", "KG1", "【示例】第一实验幼儿园", "kindergarten", 125.3388, 43.8974, 180, "seats", "", ""],
            ["公服设施", "ELD1", "【示例】宽城社区日间照料中心", "elderly_care", 125.3404, 43.8981, 60, "beds", "", ""],
        ],
        "instructions": [
            ("填写说明", "用于 15 分钟生活圈 E2SFCA 供需评估：区分「需求片区」与「公服设施」两类行。"),
            ("设施类别枚举", "支持 kindergarten（幼儿园）、primary_school（小学）、community_health（社区卫生）、elderly_care（养老设施）、park（公园绿地）。"),
            ("隐私合规提示", "仅填写社区/网格聚合人口数与设施公开容量（学位/床位/诊室），严禁包含个人姓名、身份证号或手机号。"),
        ],
    },
    "vitality": {
        "filename": "分时段人群活力聚合模板.xlsx",
        "ascii_name": "vitality_template.xlsx",
        "sheet_title": "分时段聚合活力",
        "headers": ["片区编号", "片区名称", "时段编码", "聚合人数", "经度", "纬度", "统计日期说明"],
        "rows": [
            ["Z1", "【示例】历史文化核心区", "morning_peak", 620, 125.3388, 43.8978, "工作日 08:00-09:00 聚合均值"],
            ["Z1", "【示例】历史文化核心区", "midday", 980, 125.3388, 43.8978, "工作日 12:00-13:00 聚合均值"],
            ["Z1", "【示例】历史文化核心区", "evening_peak", 840, 125.3388, 43.8978, "工作日 18:00-19:00 聚合均值"],
            ["Z1", "【示例】历史文化核心区", "night", 290, 125.3388, 43.8978, "工作日 21:00-22:00 聚合均值"],
        ],
        "instructions": [
            ("Zero-PII 隐私红线", "仅允许填写网格/片区级聚合人数，严禁出现手机号、IMSI、IMEI、MAC 地址、身份证号等任何个人标识字段。"),
            ("时段编码说明", "常用时段：morning_peak（早高峰）、midday（午间）、evening_peak（晚高峰）、night（夜间）。每个片区至少填报 2 个时段。"),
            ("数据来源建议", "可使用脱敏后的热力图网格统计、景区/商圈客流日报或课堂实地分时段人流计数均值。"),
        ],
    },
    "ownership": {
        "filename": "片区权属与更新地块台账模板.xlsx",
        "ascii_name": "ownership_template.xlsx",
        "sheet_title": "权属与改造台账",
        "headers": ["地块编号", "地块名称", "权属类型", "用地面积(㎡)", "现状建筑面积(㎡)", "现状建筑年代", "更新方式", "是否历史保护", "备注"],
        "rows": [
            ["P01", "【示例】老厂房文创片区", "国有划拨", 18500, 14200, 1978, "保留修缮+功能置换", "是", "含2栋工业遗存保留建筑"],
            ["P02", "【示例】站前老旧住宅片", "业主共有", 24000, 38400, 1986, "综合整治微更新", "否", "重点补齐适老与停车设施"],
            ["P03", "【示例】滨河低效仓储地块", "国有出让", 15200, 9100, 1994, "拆除重建", "否", "可腾退部分滨水公共绿地"],
        ],
        "instructions": [
            ("填写说明", "用于城市更新单元权属梳理、拆改留分类统计与资金测算前置台账整理。"),
            ("更新方式建议", "可填写「保留修缮」「综合整治微更新」「拆除重建」「局部插建」等中文分类。"),
            ("合规提示", "请仅登记地块级/宗地级汇总权属类别，不要填写个人户主姓名与私人证件号码。"),
        ],
    },
}


def _build_template_xlsx_bytes(kind: str) -> tuple[bytes, dict[str, Any]]:
    spec = _EXCEL_TEMPLATE_SPECS.get(kind)
    if not spec:
        raise HTTPException(
            status_code=404,
            detail=f"未知模板类型：{kind}（支持 poi / population_facilities / vitality / ownership）",
        )
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = spec["sheet_title"]

    header_fill = PatternFill(start_color="0071E3", end_color="0071E3", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=10, color="1D1D1F")

    ws.append(spec["headers"])
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    for row in spec["rows"]:
        ws.append(row)
    for row_cells in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cell in row_cells:
            cell.font = body_font
            cell.alignment = Alignment(vertical="center")

    for col_idx, col_cells in enumerate(ws.columns, start=1):
        col_letter = openpyxl.utils.get_column_letter(col_idx)
        max_len = max((len(str(c.value or "")) for c in col_cells), default=10)
        ws.column_dimensions[col_letter].width = min(42, max(14, max_len * 1.6 + 4))

    ws_guide = wb.create_sheet("填报说明")
    ws_guide.append(["栏目", "详细说明"])
    for cell in ws_guide[1]:
        cell.fill = header_fill
        cell.font = header_font
    for title_k, desc_v in spec["instructions"]:
        ws_guide.append([title_k, desc_v])
    ws_guide.column_dimensions["A"].width = 20
    ws_guide.column_dimensions["B"].width = 84

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue(), spec


@router.get("/templates/{kind}.xlsx")
def download_planner_excel_template(kind: str) -> Response:
    """Generate a downloadable Chinese-header Excel (.xlsx) template for urban planners."""
    clean_kind = str(kind or "").strip().lower()
    raw_bytes, spec = _build_template_xlsx_bytes(clean_kind)
    disp = f"attachment; filename=\"{spec['ascii_name']}\"; filename*=UTF-8''{quote(spec['filename'])}"
    return Response(
        content=raw_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": disp,
            "Cache-Control": "no-cache",
        },
    )


_LAYER_ZH_LABELS: dict[str, str] = {
    "boundary": "研究红线 (boundary)",
    "plots": "重点地块 (plots)",
    "buildings": "现状建筑 (buildings)",
    "roads": "道路网络 (roads)",
    "landuse": "现状用地 (landuse)",
    "water": "水系蓝线 (water)",
    "poi": "POI 兴趣点 (poi)",
    "traffic": "交通设施/流量 (traffic)",
    "gvi": "街景绿视率 (gvi)",
    "nlp": "公众舆情评论 (nlp)",
    "taskbook": "规划条件/任务书文档",
}


def _suggest_layer_from_name_and_geom(filename: str, geom_types: list[str], feature_count: int) -> str:
    low = filename.lower()
    if any(k in low for k in ("bound", "redline", "红线", "边界", "范围")):
        return "boundary"
    if any(k in low for k in ("build", "bldg", "建筑", "基底")):
        return "buildings"
    if any(k in low for k in ("road", "street", "道路", "路网")):
        return "roads"
    if any(k in low for k in ("landuse", "用地", "控规")):
        return "landuse"
    if any(k in low for k in ("water", "river", "水系", "蓝线")):
        return "water"
    if any(k in low for k in ("plot", "parcel", "地块")):
        return "plots"
    gset = set(geom_types)
    if gset <= {"LineString", "MultiLineString"} and gset:
        return "roads"
    if gset <= {"Point", "MultiPoint"} and gset:
        return "poi"
    if gset & {"Polygon", "MultiPolygon"}:
        if feature_count <= 2:
            return "boundary"
        if feature_count > 60:
            return "buildings"
        return "plots"
    return "plots"


def _suggest_tabular_layer(filename: str, columns: list[str]) -> tuple[str, dict[str, str]]:
    from src.core.spatial_engine_v2 import SpatialEngineV2

    col_map = {str(c).strip().lower(): str(c).strip() for c in columns}
    mapping_out: dict[str, str] = {}
    checks = [
        ("lon", SpatialEngineV2._LON_ALIASES),
        ("lat", SpatialEngineV2._LAT_ALIASES),
        ("name", SpatialEngineV2._NAME_ALIASES),
        ("category", SpatialEngineV2._CAT_ALIASES),
        ("address", SpatialEngineV2._ADDR_ALIASES),
        ("volume", ("volume", "flow", "流量", "交通量", "客流量", "车流量")),
        ("congestion", ("congestion", "拥堵", "拥堵指数", "拥堵度")),
        ("gvi", ("gvi", "gvi_pct", "gvi_ratio", "绿视率", "绿视率(%)")),
        ("svf", ("svf", "天空开敞度", "天空视角")),
        ("text", ("text", "评论", "内容", "评论内容", "文本", "留言")),
    ]
    for canonical, aliases in checks:
        matched = SpatialEngineV2._pick_col(col_map, aliases)
        if matched:
            mapping_out[matched] = canonical

    low = filename.lower()
    mapped_vals = set(mapping_out.values())
    if "gvi" in mapped_vals or "gvi" in low or "绿视" in low:
        return "gvi", mapping_out
    if "volume" in mapped_vals or "congestion" in mapped_vals or "traffic" in low or "交通" in low:
        return "traffic", mapping_out
    if "text" in mapped_vals and "lon" not in mapped_vals:
        return "nlp", mapping_out
    return "poi", mapping_out


def _json_safe_records(df: Any, limit: int = 5) -> list[dict[str, Any]]:
    import math

    rows: list[dict[str, Any]] = []
    for rec in df.head(limit).to_dict(orient="records"):
        clean: dict[str, Any] = {}
        for k, v in rec.items():
            if v is None:
                clean[str(k)] = None
            elif isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                clean[str(k)] = None
            elif isinstance(v, (str, int, float, bool)):
                clean[str(k)] = v
            else:
                clean[str(k)] = str(v)
        rows.append(clean)
    return rows


def _convert_uploaded_vector_to_fc(
    raw: bytes,
    filename: str,
    *,
    source_crs: str | None = None,
    coord_system: str | None = None,
    geometry_hint: str | None = None,
) -> dict[str, Any]:
    """Convert uploaded .shp.zip / .kml / .kmz / .dxf / .geojson into normalized WGS-84 FeatureCollection."""
    import geopandas as gpd
    from pyproj import CRS
    from shapely.geometry import mapping as shapely_mapping, shape as shapely_shape
    from src.core.spatial_engine_v2 import SpatialEngineV2

    suffix = Path(filename).suffix.lower()
    warnings: list[str] = []
    file_family = "unknown"
    coord_hint = "WGS-84 经纬度"
    detected_layers: list[str] = []
    fc: dict[str, Any] = {"type": "FeatureCollection", "features": []}

    if suffix in {".geojson", ".json"}:
        file_family = "gis_geojson"
        try:
            parsed = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:
            raise HTTPException(422, f"GeoJSON 文件解析失败：{exc}") from exc
        if isinstance(parsed, dict) and parsed.get("type") == "FeatureCollection":
            feats = list(parsed.get("features") or [])
        elif isinstance(parsed, dict) and parsed.get("type") == "Feature":
            feats = [parsed]
        elif isinstance(parsed, dict) and parsed.get("type") in {
            "Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon", "GeometryCollection"
        }:
            feats = [{"type": "Feature", "geometry": parsed, "properties": {}}]
        elif isinstance(parsed, list):
            feats = [
                f if isinstance(f, dict) and f.get("type") == "Feature"
                else {"type": "Feature", "geometry": f.get("geometry", f), "properties": {k: v for k, v in f.items() if k != "geometry"}}
                for f in parsed if isinstance(f, dict)
            ]
        else:
            raise HTTPException(422, "无法识别该 JSON 中的地理要素结构。")
        if len(feats) > _MAX_CONVERT_FEATURES:
            raise HTTPException(413, f"要素数量超过上限（{_MAX_CONVERT_FEATURES} 条），请先裁剪范围后重试。")
        fc = {"type": "FeatureCollection", "features": feats}
        cs = SpatialEngineV2._normalize_coord_system(coord_system)
        if cs == "gcj02":
            from src.utils.geo_transform import transform_geojson_gcj02_to_wgs84

            fc = transform_geojson_gcj02_to_wgs84(fc)
            coord_hint = "已从高德 GCJ-02 自动纠偏至 WGS-84"
        elif cs == "bd09":
            geoms = [shapely_shape(f["geometry"]) for f in fc["features"] if f.get("geometry")]
            props = [f.get("properties") or {} for f in fc["features"] if f.get("geometry")]
            gdf = gpd.GeoDataFrame(props, geometry=geoms, crs="EPSG:4326")
            gdf = SpatialEngineV2._apply_coord_system_gdf(gdf, "bd09")
            fc = {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "geometry": shapely_mapping(g), "properties": p}
                    for g, p in zip(gdf.geometry, props)
                ],
            }
            coord_hint = "已从百度 BD-09 自动纠偏至 WGS-84"

    elif suffix == ".zip":
        file_family = "gis_shapefile_zip"
        decoded_fc = None
        try:
            from desktop.backend import overlay_shapefile

            decoded_fc = overlay_shapefile.decode(raw)
            coord_hint = "标准 Shapefile（支持 WGS84 / Web Mercator / CGCS2000 / 西安80 / 北京54 自动重投影至 WGS-84）"
        except Exception:
            decoded_fc = None

        if decoded_fc is not None:
            fc = decoded_fc
        else:
            with tempfile.TemporaryDirectory(prefix="ud-convert-zip-") as tmp:
                tmp_path = Path(tmp)
                zip_path = tmp_path / "bundle.zip"
                zip_path.write_bytes(raw)
                extracted_dir = tmp_path / "extracted"
                extracted_dir.mkdir(parents=True, exist_ok=True)
                try:
                    safe_extract_zip(zip_path, extracted_dir)
                except Exception as exc:
                    raise HTTPException(422, f"ZIP 解压失败：{exc}") from exc
                shp_files = [p for p in extracted_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".shp", ".geojson", ".kml", ".gpkg"}]
                if not shp_files:
                    raise HTTPException(422, "ZIP 压缩包内未找到 .shp / .geojson / .kml 矢量文件。")
                target_file = shp_files[0]
                try:
                    gdf = gpd.read_file(target_file)
                except Exception as exc:
                    raise HTTPException(422, f"Shapefile 读取失败：{exc}") from exc
                if len(gdf) > _MAX_CONVERT_FEATURES:
                    raise HTTPException(413, f"要素数量超过上限（{_MAX_CONVERT_FEATURES} 条）。")
                if gdf.crs is None:
                    if source_crs:
                        gdf = gdf.set_crs(CRS.from_user_input(source_crs.strip()))
                    else:
                        raise HTTPException(422, "Shapefile 缺少 .prj 坐标系定义，请附带 .prj 或填写源坐标系（如 EPSG:4526）。")
                orig_crs = str(gdf.crs)
                gdf = gdf.to_crs("EPSG:4326")
                gdf = SpatialEngineV2._apply_coord_system_gdf(gdf, coord_system)
                coord_hint = f"源坐标系 {orig_crs} → 已自动重投影至 WGS-84"
                fc = json.loads(gdf.to_json(drop_id=True))

    elif suffix in {".kml", ".kmz"}:
        file_family = "gis_kmz" if suffix == ".kmz" else "gis_kml"
        with tempfile.TemporaryDirectory(prefix="ud-convert-kml-") as tmp:
            tmp_path = Path(tmp)
            src_path = tmp_path / (Path(filename).name or f"input{suffix}")
            src_path.write_bytes(raw)
            try:
                gdf = SpatialEngineV2._read_kml_or_kmz(src_path, tmp_path)
            except Exception as exc:
                raise HTTPException(422, f"KML/KMZ 解析失败：{exc}") from exc
            if len(gdf) > _MAX_CONVERT_FEATURES:
                raise HTTPException(413, f"要素数量超过上限（{_MAX_CONVERT_FEATURES} 条）。")
            if gdf.crs is None:
                gdf = gdf.set_crs("EPSG:4326")
            else:
                gdf = gdf.to_crs("EPSG:4326")
            gdf = SpatialEngineV2._apply_coord_system_gdf(gdf, coord_system)
            coord_hint = "KML/KMZ 标准 WGS-84 经纬度"
            fc = json.loads(gdf.to_json(drop_id=True))

    elif suffix == ".dxf":
        file_family = "cad_dxf"
        from desktop.backend.harness_modeling.cad_dxf import import_and_audit_dxf

        audit = import_and_audit_dxf(raw, filename=filename, source_crs=source_crs)
        if audit.get("status") == "blocked":
            raise HTTPException(422, str(audit.get("guidance") or "DXF 解析失败。"))
        detected_layers = [str(l.get("name")) for l in (audit.get("layers") or []) if isinstance(l, dict) and l.get("name")]
        warnings.extend(str(w.get("message") or "") for w in (audit.get("warnings") or []) if isinstance(w, dict))
        overlay_fc = audit.get("overlay_geojson") or {}
        preview_fc = audit.get("preview_geojson") or {}
        if overlay_fc.get("features"):
            fc = overlay_fc
            coord_hint = "DXF 要素已转为 WGS-84 GeoJSON"
        elif preview_fc.get("features"):
            fc = preview_fc
            diag = str(audit.get("coord_diag") or "")
            if diag == "millimeters_suspected":
                coord_hint = "DXF 本地毫米级坐标（如需精准叠加地图请指定 CGCS2000 投影带）"
            elif diag == "meters_projected":
                coord_hint = "DXF 投影米制坐标（可指定 CGCS2000 EPSG 代码自动转为经纬度）"
            else:
                coord_hint = "DXF 本地米制坐标（已提取闭合多边形/线段几何）"
        else:
            raise HTTPException(422, "DXF 中未检测到闭合多段线或可用线段要素。")

    elif suffix == ".dwg":
        raise HTTPException(
            422,
            "检测到二进制 AutoCAD .dwg 文件。请先在 AutoCAD 中执行「另存为 → AutoCAD 2010 DXF (*.dxf)」后重新上传。",
        )
    else:
        raise HTTPException(422, f"暂不支持将 {suffix or '该格式'} 转为空间几何（支持 .shp.zip / .kml / .kmz / .dxf / .geojson）。")

    features = list(fc.get("features") or [])
    if geometry_hint in {"polygon", "line", "point"}:
        want = {
            "polygon": {"Polygon", "MultiPolygon"},
            "line": {"LineString", "MultiLineString"},
            "point": {"Point", "MultiPoint"},
        }[geometry_hint]
        filtered = [f for f in features if isinstance(f, dict) and (f.get("geometry") or {}).get("type") in want]
        if filtered:
            features = filtered
            fc = {"type": "FeatureCollection", "features": features}
        elif features:
            warnings.append(f"上传文件中未筛选到 {geometry_hint} 几何，已保留全部 {len(features)} 个原始要素。")

    geom_types = sorted({
        str((f.get("geometry") or {}).get("type"))
        for f in features
        if isinstance(f, dict) and (f.get("geometry") or {}).get("type")
    })
    type_zh_map = {
        "Polygon": "多边形", "MultiPolygon": "多面",
        "LineString": "折线", "MultiLineString": "多线",
        "Point": "点", "MultiPoint": "多点",
    }
    type_zh = "、".join(type_zh_map.get(gt, gt) for gt in geom_types) or "矢量"
    summary = f"已载入 {len(features)} 个{type_zh}要素 · 来源: {filename}"

    return {
        "status": "ok",
        "filename": filename,
        "file_family": file_family,
        "feature_count": len(features),
        "geometry_types": geom_types,
        "detected_layers": detected_layers,
        "coordinate_hint": coord_hint,
        "summary": summary,
        "warnings": [w for w in warnings if w],
        "geojson": fc,
    }


@router.post("/convert-geometry")
async def convert_geometry_for_picker(
    file: UploadFile = File(...),
    source_crs: str | None = Form(default=None),
    coord_system: str | None = Form(default=None),
    geometry_hint: str | None = Form(default=None),
) -> dict[str, Any]:
    """Convert uploaded SHP.zip / KML / KMZ / DXF / GeoJSON into normalized GeoJSON in memory for SpatialSourcePicker."""
    filename = Path((file.filename or "geometry.geojson").replace("\\", "/")).name or "geometry.geojson"
    raw = await file.read(_MAX_MEMORY_ANALYZE_BYTES + 1)
    if len(raw) > _MAX_MEMORY_ANALYZE_BYTES:
        raise HTTPException(413, "文件超过 20 MB 内存转换上限，请裁剪范围后重试。")
    if not raw:
        raise HTTPException(422, "上传文件为空。")
    return _convert_uploaded_vector_to_fc(
        raw,
        filename,
        source_crs=source_crs,
        coord_system=coord_system,
        geometry_hint=geometry_hint,
    )


@router.post("/smart-analyze")
async def smart_analyze_upload(
    file: UploadFile = File(...),
    source_crs: str | None = Form(default=None),
    coord_system: str | None = Form(default=None),
) -> dict[str, Any]:
    """Auto-detect uploaded planner file family (CAD/GIS/Excel/CSV/PDF/DOCX), headers, layers, and target layer."""
    from src.core.spatial_engine_v2 import SpatialEngineV2

    filename = Path((file.filename or "upload.bin").replace("\\", "/")).name or "upload.bin"
    suffix = Path(filename).suffix.lower()
    raw = await file.read(_MAX_MEMORY_ANALYZE_BYTES + 1)
    if len(raw) > _MAX_MEMORY_ANALYZE_BYTES:
        raise HTTPException(413, "文件超过 20 MB 智能识别上限。")
    if not raw:
        raise HTTPException(422, "上传文件为空。")

    # 1. Binary AutoCAD DWG (actionable guidance)
    if suffix == ".dwg" or (len(raw) >= 6 and raw[:4] == b"AC10" and b"SECTION" not in raw[:512]):
        return {
            "status": "blocked",
            "filename": filename,
            "file_family": "cad_dwg_unsupported",
            "suggested_layer": "boundary",
            "suggested_layer_label": _LAYER_ZH_LABELS["boundary"],
            "detected_layers": [],
            "columns": [],
            "column_mapping": {},
            "sample_rows": [],
            "feature_count": 0,
            "coordinate_hint": "检测到二进制 DWG 图纸",
            "summary": "检测到二进制 AutoCAD .dwg 文件，请先在 AutoCAD 中执行「另存为 → AutoCAD 2010 DXF (*.dxf)」后重新拖入。",
        }

    # 2. Tabular Excel / CSV
    if suffix in {".xlsx", ".xls", ".csv"}:
        with tempfile.TemporaryDirectory(prefix="ud-smart-tab-") as tmp:
            tmp_file = Path(tmp) / filename
            tmp_file.write_bytes(raw)
            try:
                df = SpatialEngineV2._read_tabular_file(tmp_file)
            except Exception as exc:
                raise HTTPException(422, f"表格解析失败：{exc}") from exc
        cols = [str(c) for c in df.columns]
        suggested, col_mapping = _suggest_tabular_layer(filename, cols)
        sample_rows = _json_safe_records(df, limit=5)
        has_lonlat = "lon" in col_mapping.values() and "lat" in col_mapping.values()
        coord_hint = (
            "检测到经纬度列，默认按 WGS-84 解析（若来自高德/百度可一键勾选 GCJ-02 / BD-09 纠偏）"
            if has_lonlat
            else "未检测到经纬度列（可作为属性/文本台账导入）"
        )
        mapped_preview = "、".join(f"{src}→{dst}" for src, dst in list(col_mapping.items())[:6]) or "未匹配标准空间字段"
        return {
            "status": "ok",
            "filename": filename,
            "file_family": "tabular_excel" if suffix in {".xlsx", ".xls"} else "tabular_csv",
            "suggested_layer": suggested,
            "suggested_layer_label": _LAYER_ZH_LABELS.get(suggested, suggested),
            "detected_layers": [],
            "columns": cols,
            "column_mapping": col_mapping,
            "sample_rows": sample_rows,
            "feature_count": int(len(df)),
            "row_count": int(len(df)),
            "coordinate_hint": coord_hint,
            "summary": (
                f"识别为{'Excel' if suffix in {'.xlsx', '.xls'} else 'CSV'}表格，共 {len(df)} 行 {len(cols)} 列，"
                f"推荐导入至「{_LAYER_ZH_LABELS.get(suggested, suggested)}」（已自动匹配：{mapped_preview}）。"
            ),
        }

    # 3. Planning documents (PDF / DOCX / PPTX / TXT / MD)
    if suffix in {".pdf", ".docx", ".pptx", ".doc", ".md", ".txt"}:
        md_text, parse_status = _convert_file_to_markdown(filename, raw)
        keywords = _extract_planning_keywords(md_text)
        lines = [ln.strip() for ln in md_text.splitlines() if ln.strip()][:5]
        return {
            "status": "ok",
            "filename": filename,
            "file_family": "document_planning",
            "suggested_layer": "taskbook",
            "suggested_layer_label": _LAYER_ZH_LABELS["taskbook"],
            "detected_layers": [],
            "columns": ["提取摘要段落"],
            "column_mapping": {},
            "sample_rows": [{"行号": i + 1, "文本预览": ln[:120]} for i, ln in enumerate(lines)],
            "feature_count": len(md_text),
            "char_count": len(md_text),
            "keywords": keywords,
            "parse_status": parse_status,
            "coordinate_hint": "规划文本资料（无需空间坐标系）",
            "summary": (
                f"识别为规划条件/任务书文档（{len(md_text)} 字），命中关键词："
                f"{'、'.join(keywords[:6]) if keywords else '常规规划文本'}，可直接提取控规指标。"
            ),
        }

    # 4. Spatial Vector Files (DXF / SHP.zip / KML / KMZ / GeoJSON)
    if suffix in {".dxf", ".zip", ".kml", ".kmz", ".geojson", ".json"}:
        converted = _convert_uploaded_vector_to_fc(
            raw,
            filename,
            source_crs=source_crs,
            coord_system=coord_system,
        )
        feats = converted["geojson"].get("features") or []
        suggested = _suggest_layer_from_name_and_geom(
            filename, converted["geometry_types"], converted["feature_count"]
        )
        sample_props = [
            {str(k): (v if isinstance(v, (str, int, float, bool)) or v is None else str(v))
             for k, v in (f.get("properties") or {}).items()}
            for f in feats[:5]
        ]
        all_cols = list(dict.fromkeys(k for row in sample_props for k in row.keys()))
        return {
            "status": "ok",
            "filename": filename,
            "file_family": converted["file_family"],
            "suggested_layer": suggested,
            "suggested_layer_label": _LAYER_ZH_LABELS.get(suggested, suggested),
            "detected_layers": converted["detected_layers"] or converted["geometry_types"],
            "geometry_types": converted["geometry_types"],
            "columns": all_cols,
            "column_mapping": {},
            "sample_rows": sample_props,
            "feature_count": converted["feature_count"],
            "coordinate_hint": converted["coordinate_hint"],
            "warnings": converted["warnings"],
            "summary": (
                f"识别为矢量数据（{converted['file_family']}），共 {converted['feature_count']} 个要素，"
                f"推荐导入至「{_LAYER_ZH_LABELS.get(suggested, suggested)}」。{converted['coordinate_hint']}。"
            ),
        }

    raise HTTPException(
        422,
        f"暂不支持自动识别 {suffix or '该类型'} 文件（支持 .dxf / .shp.zip / .kml / .kmz / .geojson / .xlsx / .csv / .pdf / .docx）。",
    )
