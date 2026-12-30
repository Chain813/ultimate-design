"""Site ingestion, 16-category asset catalog, quality check, MarkItDown, and Streetview router (Stage 00-03)."""

from __future__ import annotations

import inspect
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any
import zipfile

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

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
    engine: Any, layer_type: str, file_path: str, project_id: str | None = None, source_crs: str | None = None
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

    if len(kwargs) >= 2:
        return fn(**kwargs)
    return fn(layer_type, file_path)


@router.post("/ingest/local")
def ingest_local_file(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Ingest a local GIS/CSV file directly by path (from Electron dialog or drag-and-drop)."""
    layer_type = str(payload.get("layer_type") or payload.get("layer") or "plots").strip()
    raw_path = str(payload.get("file_path") or payload.get("path") or "").strip()
    project_id = payload.get("project_id")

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
                engine, layer_type, str(ingest_path), project_id=get_active_project_id(), source_crs=payload.get("source_crs")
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


def _unpack_vector_zip(archive: Path, target: Path) -> Path:
    try:
        safe_extract_zip(archive, target)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("无法读取 ZIP 文件。") from exc
    candidates = [
        p
        for p in target.rglob("*")
        if p.is_file() and p.suffix.lower() in {".shp", ".geojson", ".gpkg", ".dxf", ".csv"}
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
            engine, layer_type, str(target_for_ingest), project_id=active_id, source_crs=source_crs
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


@router.get("/catalog")
def get_asset_catalog() -> dict[str, Any]:
    """Return the 16-category urban planning data asset tree, file existence, sizes, and readiness."""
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

        categories_out.append({
            "id": cid,
            "title": cat.get("title") or cat.get("name", ""),
            "icon": cat.get("icon", "📄"),
            "description": "本工程重点地块边界" if cid == "key_plots" else cat.get("description", ""),
            "target_path": rel_path if demo else "",
            "accept": list(cat.get("accept", [])),
            "format_desc": cat.get("format_desc", ""),
            "required": bool(cat.get("required", False)),
            "exists": bool(exists),
            "size": size_str,
            "record_count": count,
            "status_label": "已挂载" if exists else ("必备缺失" if cat.get("required") else "可选未传"),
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
        results.append({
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
